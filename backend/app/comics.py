import hashlib
import html
import io
import json
import logging
import mimetypes
import re
import threading
import time
import unicodedata
import zipfile
from pathlib import Path
from typing import Any, Optional

from .config import COMIC_ARCHIVE_EXTS, COMIC_COVERS_DIR, COMIC_ROOTS, IMAGE_EXTS
from .db import db_session

logger = logging.getLogger("vamos.cinema.comics")

_comic_scan_lock = threading.Lock()
_comic_scan_state: dict[str, Any] = {
    "running": False,
    "scanned": 0,
    "total": 0,
    "last_finished": 0,
}


def get_comic_scan_status() -> dict[str, Any]:
    return dict(_comic_scan_state)


def _unescape_text(text: str) -> str:
    s = text or ""
    for _ in range(3):
        nxt = html.unescape(s)
        if nxt == s:
            break
        s = nxt
    return s


def _natural_sort_key(text: str) -> list[Any]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", text)]


_RANK_PREFIX_RE = re.compile(r"^(?:#|\[)?(\d{1,5})(?:\])?[\s._\-—、]+(.+)$")


def _norm_match_key(name: str) -> str:
    s = unicodedata.normalize("NFC", _unescape_text(name))
    s = re.sub(r"\s+", " ", s).strip().lower()
    for ext in (".zip", ".cbz"):
        if s.endswith(ext):
            s = s[:-len(ext)]
    return s.strip()


def _register_rank_value(rank_map: dict[str, int], val: str, rank: int) -> None:
    k = _norm_match_key(val)
    if k and k not in rank_map:
        rank_map[k] = rank
    # Also register top-level collection folder if written as "CollectionDir/chapter.zip"
    if "/" in val or "\\" in val:
        top = val.replace("\\", "/").split("/", 1)[0]
        tk = _norm_match_key(top)
        if tk and tk not in rank_map:
            rank_map[tk] = rank


def _load_root_rank_map(root_dir: Path) -> dict[str, int]:
    """
    Load optional ranking manifest from root_dir:
      - ranking.json: ["a.zip", "b.zip"] or [{"rank": 1, "file": "a.zip", "title": "..."}]
      - order.txt: one filename/title per line (optional leading rank + tab/space, '#' comments ignored)
    Returns normalized_key -> 1-based rank integer.
    """
    rank_map: dict[str, int] = {}

    json_path = root_dir / "ranking.json"
    if json_path.is_file():
        try:
            raw = json.loads(json_path.read_text(encoding="utf-8", errors="replace"))
            items = raw.get("items") if isinstance(raw, dict) else raw
            if isinstance(items, list):
                for idx, entry in enumerate(items, start=1):
                    if isinstance(entry, str):
                        _register_rank_value(rank_map, entry, idx)
                    elif isinstance(entry, dict):
                        r = int(entry.get("rank") or idx)
                        for field in ("file", "filename", "name", "title"):
                            val = entry.get(field)
                            if isinstance(val, str) and val.strip():
                                _register_rank_value(rank_map, val, r)
        except Exception as exc:
            logger.warning("Failed to parse %s: %s", json_path, exc)

    txt_path = root_dir / "order.txt"
    if txt_path.is_file():
        try:
            seq = 0
            for raw_line in txt_path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                seq += 1
                # Support "1\tfilename.zip" or plain "filename.zip"
                if "\t" in line:
                    left, right = line.split("\t", 1)
                    if left.strip().isdigit() and right.strip():
                        r_num = int(left.strip())
                        _register_rank_value(rank_map, right, r_num)
                        continue
                _register_rank_value(rank_map, line, seq)
        except Exception as exc:
            logger.warning("Failed to parse %s: %s", txt_path, exc)

    return rank_map


def _resolve_comic_title_and_rank(entry_name: str, is_file: bool, rank_map: dict[str, int]) -> tuple[str, Optional[int]]:
    raw_stem = Path(entry_name).stem if is_file else entry_name
    display_title = _unescape_text(raw_stem).strip()

    # 1. Exact match in ranking.json / order.txt (by full filename or stem)
    rank = rank_map.get(_norm_match_key(entry_name)) or rank_map.get(_norm_match_key(raw_stem))

    # 2. Fallback: numeric prefix like "001_作品名.zip" or "[001] 作品名.zip"
    if rank is None:
        m = _RANK_PREFIX_RE.match(display_title)
        if m:
            num = int(m.group(1))
            rest = m.group(2).strip()
            if 1 <= num <= 9999 and len(rest) >= 2:
                rank = num
                display_title = rest
                # Also check manifest against stripped title
                rank = rank_map.get(_norm_match_key(rest), rank)

    return display_title, rank


def _is_valid_image_entry(name: str) -> bool:
    low = name.lower()
    if low.startswith("__macosx/") or "/__macosx/" in low:
        return False
    base = Path(name).name
    if base.startswith(".") or base.startswith("._"):
        return False
    return Path(base).suffix.lower() in IMAGE_EXTS


def _make_cover_webp(raw_bytes: bytes, cache_key: str, max_width: int = 480) -> str:
    COMIC_COVERS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = COMIC_COVERS_DIR / f"{cache_key}.webp"
    if out_path.exists() and out_path.stat().st_size > 200:
        return str(out_path)
    try:
        from PIL import Image

        with Image.open(io.BytesIO(raw_bytes)) as img:
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGB")
            if img.width > max_width:
                ratio = max_width / float(img.width)
                img = img.resize((max_width, max(1, int(img.height * ratio))), Image.Resampling.LANCZOS)
            img.save(out_path, format="WEBP", quality=82, method=4)
        return str(out_path)
    except Exception as exc:
        logger.warning("Pillow cover resize failed, falling back to raw bytes: %s", exc)
        fallback = COMIC_COVERS_DIR / f"{cache_key}.jpg"
        fallback.write_bytes(raw_bytes)
        return str(fallback)


def resize_page_bytes(raw_bytes: bytes, orig_name: str, max_width: int = 0) -> tuple[bytes, str]:
    """Return (image_bytes, media_type). When max_width > 0, downscale and encode to WebP for fast WAN reading."""
    if max_width and max_width > 0:
        try:
            from PIL import Image

            with Image.open(io.BytesIO(raw_bytes)) as img:
                if img.mode not in ("RGB", "RGBA"):
                    img = img.convert("RGB")
                if img.width > max_width:
                    ratio = max_width / float(img.width)
                    img = img.resize((max_width, max(1, int(img.height * ratio))), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                img.save(buf, format="WEBP", quality=80, method=3)
                return buf.getvalue(), "image/webp"
        except Exception as exc:
            logger.warning("Page resize fallback for %s: %s", orig_name, exc)

    ext = Path(orig_name).suffix.lower()
    mime = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }.get(ext) or mimetypes.guess_type(orig_name)[0] or "image/jpeg"
    return raw_bytes, mime


def read_comic_page(source_type: str, abs_path: str, page_entry: str, max_width: int = 0) -> tuple[bytes, str]:
    p = Path(abs_path)
    if source_type == "zip":
        with zipfile.ZipFile(p, "r") as zf:
            raw = zf.read(page_entry)
    else:
        target = (p / page_entry).resolve()
        if not str(target).startswith(str(p.resolve())) or not target.is_file():
            raise FileNotFoundError(page_entry)
        raw = target.read_bytes()
    return resize_page_bytes(raw, page_entry, max_width=max_width)


def _discover_comic_buckets(root_dir: Path, is_private: bool) -> list[tuple[str, str, Path, bool]]:
    """
    Discover structured buckets under root_dir:
      - day/<YYYY-MM-DD>/  -> ("day", "<YYYY-MM-DD>", dir_path, is_private)
      - year/<YYYY>/       -> ("year", "<YYYY>", dir_path, is_private)
      - direct entries in root_dir (excluding day/year and dotfiles) -> ("other", "", root_dir, is_private)
    """
    buckets: list[tuple[str, str, Path, bool]] = []
    if not root_dir.exists() or not root_dir.is_dir():
        return buckets

    for sub_type in ("day", "year"):
        sub_root = root_dir / sub_type
        if sub_root.is_dir():
            for child in sorted(sub_root.iterdir(), key=lambda x: _natural_sort_key(x.name), reverse=True):
                if child.name.startswith(".") or not child.is_dir():
                    continue
                buckets.append((sub_type, child.name, child, is_private))

    has_direct = False
    for entry in root_dir.iterdir():
        if entry.name.startswith(".") or entry.name in ("day", "year"):
            continue
        if (entry.is_file() and entry.suffix.lower() in COMIC_ARCHIVE_EXTS) or entry.is_dir():
            has_direct = True
            break
    if has_direct:
        buckets.append(("other", "", root_dir, is_private))

    return buckets


def _comic_norm_keys(entry_name: str, is_file: bool, display_title: str) -> set[str]:
    keys: set[str] = set()
    for raw in (entry_name, Path(entry_name).stem if is_file else entry_name, display_title):
        k = _norm_match_key(raw)
        if k:
            keys.add(k)
    return keys


def _scan_chapter_entry(
    ch_entry: Path,
    existing_chapters: dict[str, dict[str, Any]],
) -> Optional[dict[str, Any]]:
    ch_is_file = ch_entry.is_file()
    ch_key = f"ch:{ch_entry.resolve()}"
    ch_title = _unescape_text(ch_entry.stem if ch_is_file else ch_entry.name).strip()

    if ch_is_file and ch_entry.suffix.lower() in COMIC_ARCHIVE_EXTS:
        ch_source = "zip"
        try:
            st = ch_entry.stat()
        except OSError:
            return None
        f_size = st.st_size
        f_mtime = int(st.st_mtime)
        dir_pages: list[str] = []
    elif ch_entry.is_dir():
        img_files = [
            p for p in ch_entry.rglob("*")
            if p.is_file() and _is_valid_image_entry(p.relative_to(ch_entry).as_posix())
        ]
        if not img_files:
            return None
        ch_source = "dir"
        dir_pages = sorted([p.relative_to(ch_entry).as_posix() for p in img_files], key=_natural_sort_key)
        f_size = sum(p.stat().st_size for p in img_files)
        f_mtime = max(int(p.stat().st_mtime) for p in img_files)
    else:
        return None

    prev = existing_chapters.get(ch_key)
    if (
        prev
        and prev["file_size"] == f_size
        and prev["mtime"] == f_mtime
        and prev["cover_path"]
        and Path(prev["cover_path"]).exists()
    ):
        return {
            "chapter_key": ch_key,
            "title": ch_title,
            "source_type": ch_source,
            "abs_path": str(ch_entry.resolve()),
            "page_count": int(prev["page_count"]),
            "file_size": f_size,
            "mtime": f_mtime,
            "cover_path": prev["cover_path"],
            "pages_json": None,  # unchanged
            "prev_id": int(prev["id"]),
        }

    try:
        if ch_source == "zip":
            with zipfile.ZipFile(ch_entry, "r") as zf:
                pages = sorted(
                    [
                        info.filename
                        for info in zf.infolist()
                        if not info.is_dir() and _is_valid_image_entry(info.filename)
                    ],
                    key=_natural_sort_key,
                )
                if not pages:
                    return None
                first_bytes = zf.read(pages[0])
        else:
            pages = dir_pages
            first_bytes = (ch_entry / pages[0]).read_bytes()

        ckey = hashlib.md5(f"{ch_key}:{f_size}:{f_mtime}".encode("utf-8")).hexdigest()
        cover_path = _make_cover_webp(first_bytes, ckey)
    except Exception as exc:
        logger.warning("Failed to scan comic chapter %s: %s", ch_entry, exc)
        return None

    return {
        "chapter_key": ch_key,
        "title": ch_title,
        "source_type": ch_source,
        "abs_path": str(ch_entry.resolve()),
        "page_count": len(pages),
        "file_size": f_size,
        "mtime": f_mtime,
        "cover_path": cover_path,
        "pages_json": json.dumps(pages, ensure_ascii=False),
        "prev_id": int(prev["id"]) if prev else None,
    }


def scan_comics_library() -> dict[str, Any]:
    if not _comic_scan_lock.acquire(blocking=False):
        return {"skipped": True}
    _comic_scan_state["running"] = True
    _comic_scan_state["scanned"] = 0
    _comic_scan_state["total"] = 0
    try:
        now = int(time.time())
        discovered_keys: set[str] = set()
        scanned = 0

        with db_session() as conn:
            existing = {
                r["comic_key"]: dict(r)
                for r in conn.execute("SELECT id, comic_key, source_type, file_size, mtime, cover_path FROM comics").fetchall()
            }
            existing_chapters = {
                r["chapter_key"]: dict(r)
                for r in conn.execute(
                    "SELECT id, comic_id, chapter_key, page_count, file_size, mtime, cover_path FROM comic_chapters"
                ).fetchall()
            }

        # Discover all buckets (day/*, year/*, and optional direct root entries)
        bucket_specs: list[tuple[str, str, Path, bool, dict[str, int]]] = []
        work_items: list[tuple[Path, str, str, bool, dict[str, int]]] = []
        for root_dir, _label, is_private in COMIC_ROOTS:
            for b_type, b_key, b_dir, b_priv in _discover_comic_buckets(root_dir, is_private):
                rank_map = _load_root_rank_map(b_dir)
                bucket_specs.append((b_type, b_key, b_dir, b_priv, rank_map))
                for entry in sorted(b_dir.iterdir(), key=lambda x: _natural_sort_key(x.name)):
                    if entry.name.startswith("."):
                        continue
                    if b_type == "other" and entry.name in ("day", "year"):
                        continue
                    if (entry.is_file() and entry.suffix.lower() in COMIC_ARCHIVE_EXTS) or entry.is_dir():
                        work_items.append((entry, b_type, b_key, b_priv, rank_map))

        _comic_scan_state["total"] = len(work_items)

        # local_comics_by_bucket[(b_type, b_key)] -> list of (comic_id, rank_order, norm_keys)
        local_comics_by_bucket: dict[tuple[str, str], list[tuple[int, Optional[int], set[str]]]] = {}
        # global_by_norm_key[(is_private, norm_key)] -> comic_id (for cross-bucket dedup resolution)
        global_by_norm_key: dict[tuple[bool, str], int] = {}

        for entry, b_type, b_key, is_private, rank_map in work_items:
            is_file = entry.is_file()
            title, rank_order = _resolve_comic_title_and_rank(entry.name, is_file, rank_map)
            comic_key = f"{'priv' if is_private else 'pub'}:{entry.resolve()}"
            nkeys = _comic_norm_keys(entry.name, is_file, title)
            prev = existing.get(comic_key)

            # Check if entry is a multi-chapter collection folder (contains child zip/cbz or image subdirs)
            if entry.is_dir():
                child_entries = [
                    p for p in sorted(entry.iterdir(), key=lambda x: _natural_sort_key(x.name))
                    if not p.name.startswith(".")
                    and ((p.is_file() and p.suffix.lower() in COMIC_ARCHIVE_EXTS) or p.is_dir())
                ]
                scanned_chapters: list[dict[str, Any]] = []
                for ch_entry in child_entries:
                    ch_info = _scan_chapter_entry(ch_entry, existing_chapters)
                    if ch_info:
                        scanned_chapters.append(ch_info)

                if scanned_chapters:
                    discovered_keys.add(comic_key)
                    total_pages = sum(c["page_count"] for c in scanned_chapters)
                    total_size = sum(c["file_size"] for c in scanned_chapters)
                    max_mtime = max(c["mtime"] for c in scanned_chapters)
                    cover_path = scanned_chapters[0]["cover_path"]
                    ch_count = len(scanned_chapters)

                    with db_session() as conn:
                        if prev:
                            comic_id = int(prev["id"])
                            conn.execute(
                                """
                                UPDATE comics
                                SET title=?, source_type='collection', abs_path=?, is_private=?,
                                    bucket_type=?, bucket_key=?, rank_order=?, chapter_count=?,
                                    page_count=?, file_size=?, mtime=?, cover_path=?, pages_json='[]', updated_at=?
                                WHERE id=?
                                """,
                                (
                                    title, str(entry.resolve()), int(is_private),
                                    b_type, b_key, rank_order, ch_count,
                                    total_pages, total_size, max_mtime, cover_path, now, comic_id,
                                ),
                            )
                        else:
                            cur = conn.execute(
                                """
                                INSERT INTO comics(
                                    comic_key, title, source_type, abs_path, is_private, bucket_type, bucket_key,
                                    rank_order, chapter_count, page_count, file_size, mtime, cover_path, pages_json,
                                    added_at, updated_at
                                ) VALUES(?, ?, 'collection', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', ?, ?)
                                """,
                                (
                                    comic_key, title, str(entry.resolve()), int(is_private), b_type, b_key,
                                    rank_order, ch_count, total_pages, total_size, max_mtime, cover_path,
                                    max_mtime, now,
                                ),
                            )
                            comic_id = int(cur.lastrowid)

                        kept_ch_keys: set[str] = set()
                        for ch_idx, ch in enumerate(scanned_chapters):
                            kept_ch_keys.add(ch["chapter_key"])
                            if ch["prev_id"] is not None:
                                if ch["pages_json"] is None:
                                    conn.execute(
                                        """
                                        UPDATE comic_chapters
                                        SET comic_id=?, chapter_index=?, title=?
                                        WHERE id=?
                                        """,
                                        (comic_id, ch_idx, ch["title"], ch["prev_id"]),
                                    )
                                else:
                                    conn.execute(
                                        """
                                        UPDATE comic_chapters
                                        SET comic_id=?, chapter_index=?, title=?, source_type=?, abs_path=?,
                                            page_count=?, file_size=?, mtime=?, cover_path=?, pages_json=?, updated_at=?
                                        WHERE id=?
                                        """,
                                        (
                                            comic_id, ch_idx, ch["title"], ch["source_type"], ch["abs_path"],
                                            ch["page_count"], ch["file_size"], ch["mtime"], ch["cover_path"],
                                            ch["pages_json"], now, ch["prev_id"],
                                        ),
                                    )
                            else:
                                conn.execute(
                                    """
                                    INSERT INTO comic_chapters(
                                        comic_id, chapter_key, chapter_index, title, source_type, abs_path,
                                        page_count, file_size, mtime, cover_path, pages_json, updated_at
                                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                    """,
                                    (
                                        comic_id, ch["chapter_key"], ch_idx, ch["title"], ch["source_type"],
                                        ch["abs_path"], ch["page_count"], ch["file_size"], ch["mtime"],
                                        ch["cover_path"], ch["pages_json"], now,
                                    ),
                                )

                        for row in conn.execute(
                            "SELECT id, chapter_key FROM comic_chapters WHERE comic_id = ?",
                            (comic_id,),
                        ).fetchall():
                            if row["chapter_key"] not in kept_ch_keys:
                                conn.execute("DELETE FROM comic_chapters WHERE id = ?", (row["id"],))

                        conn.execute(
                            """
                            INSERT INTO comic_rankings(bucket_type, bucket_key, comic_id, rank_order)
                            VALUES(?, ?, ?, ?)
                            ON CONFLICT(bucket_type, bucket_key, comic_id) DO UPDATE SET rank_order = excluded.rank_order
                            """,
                            (b_type, b_key, comic_id, rank_order),
                        )

                    local_comics_by_bucket.setdefault((b_type, b_key), []).append((comic_id, rank_order, nkeys))
                    for nk in nkeys:
                        if (is_private, nk) not in global_by_norm_key:
                            global_by_norm_key[(is_private, nk)] = comic_id
                    scanned += 1
                    _comic_scan_state["scanned"] = scanned
                    continue

            # Regular single-chapter comic (.zip/.cbz or flat image folder)
            source_type = ""
            pages: list[str] = []
            f_size = 0
            f_mtime = 0

            if is_file and entry.suffix.lower() in COMIC_ARCHIVE_EXTS:
                source_type = "zip"
                try:
                    st = entry.stat()
                except OSError:
                    continue
                f_size = st.st_size
                f_mtime = int(st.st_mtime)
            elif entry.is_dir():
                img_files = [
                    p for p in entry.rglob("*")
                    if p.is_file() and _is_valid_image_entry(p.relative_to(entry).as_posix())
                ]
                if not img_files:
                    continue
                source_type = "dir"
                pages = sorted(
                    [p.relative_to(entry).as_posix() for p in img_files],
                    key=_natural_sort_key,
                )
                f_size = sum(p.stat().st_size for p in img_files)
                f_mtime = max(int(p.stat().st_mtime) for p in img_files)
            else:
                continue

            discovered_keys.add(comic_key)

            comic_id = 0
            if (
                prev
                and prev["source_type"] == source_type
                and prev["file_size"] == f_size
                and prev["mtime"] == f_mtime
                and prev["cover_path"]
                and Path(prev["cover_path"]).exists()
            ):
                comic_id = int(prev["id"])
                with db_session() as conn:
                    conn.execute(
                        "UPDATE comics SET title=?, bucket_type=?, bucket_key=?, rank_order=?, chapter_count=1 WHERE id=?",
                        (title, b_type, b_key, rank_order, comic_id),
                    )
                    conn.execute(
                        """
                        INSERT INTO comic_rankings(bucket_type, bucket_key, comic_id, rank_order)
                        VALUES(?, ?, ?, ?)
                        ON CONFLICT(bucket_type, bucket_key, comic_id) DO UPDATE SET rank_order = excluded.rank_order
                        """,
                        (b_type, b_key, comic_id, rank_order),
                    )
            else:
                cover_path = ""
                try:
                    if source_type == "zip":
                        with zipfile.ZipFile(entry, "r") as zf:
                            pages = sorted(
                                [
                                    info.filename
                                    for info in zf.infolist()
                                    if not info.is_dir() and _is_valid_image_entry(info.filename)
                                ],
                                key=_natural_sort_key,
                            )
                            if not pages:
                                continue
                            first_bytes = zf.read(pages[0])
                    else:
                        first_bytes = (entry / pages[0]).read_bytes()

                    ckey = hashlib.md5(f"{comic_key}:{f_size}:{f_mtime}".encode("utf-8")).hexdigest()
                    cover_path = _make_cover_webp(first_bytes, ckey)
                except Exception as exc:
                    logger.warning("Failed to scan comic %s: %s", entry, exc)
                    continue

                # Commit per comic so items appear immediately and never hold DB lock during ZIP/Pillow I/O
                with db_session() as conn:
                    if prev:
                        comic_id = int(prev["id"])
                        conn.execute(
                            """
                            UPDATE comics
                            SET title=?, source_type=?, abs_path=?, is_private=?, bucket_type=?, bucket_key=?,
                                rank_order=?, chapter_count=1, page_count=?, file_size=?, mtime=?, cover_path=?,
                                pages_json=?, updated_at=?
                            WHERE id=?
                            """,
                            (
                                title, source_type, str(entry.resolve()), int(is_private), b_type, b_key,
                                rank_order, len(pages), f_size, f_mtime, cover_path,
                                json.dumps(pages, ensure_ascii=False), now, comic_id,
                            ),
                        )
                    else:
                        cur = conn.execute(
                            """
                            INSERT INTO comics(
                                comic_key, title, source_type, abs_path, is_private, bucket_type, bucket_key,
                                rank_order, chapter_count, page_count, file_size, mtime, cover_path, pages_json,
                                added_at, updated_at
                            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                comic_key, title, source_type, str(entry.resolve()), int(is_private), b_type, b_key,
                                rank_order, len(pages), f_size, f_mtime, cover_path,
                                json.dumps(pages, ensure_ascii=False), f_mtime, now,
                            ),
                        )
                        comic_id = int(cur.lastrowid)
                    conn.execute(
                        """
                        INSERT INTO comic_rankings(bucket_type, bucket_key, comic_id, rank_order)
                        VALUES(?, ?, ?, ?)
                        ON CONFLICT(bucket_type, bucket_key, comic_id) DO UPDATE SET rank_order = excluded.rank_order
                        """,
                        (b_type, b_key, comic_id, rank_order),
                    )

            local_comics_by_bucket.setdefault((b_type, b_key), []).append((comic_id, rank_order, nkeys))
            for nk in nkeys:
                if (is_private, nk) not in global_by_norm_key:
                    global_by_norm_key[(is_private, nk)] = comic_id

            scanned += 1
            _comic_scan_state["scanned"] = scanned

        # Remove comics that no longer exist on disk
        with db_session() as conn:
            for row in conn.execute("SELECT id, comic_key FROM comics").fetchall():
                if row["comic_key"] not in discovered_keys:
                    conn.execute("DELETE FROM comics WHERE id = ?", (row["id"],))

        # Rebuild comic_rankings per bucket, including cross-bucket deduplicated matches from ranking.json/order.txt
        merged_buckets: dict[tuple[str, str], dict[int, Optional[int]]] = {}
        for b_type, b_key, _b_dir, is_private, rank_map in bucket_specs:
            bucket_entries = merged_buckets.setdefault((b_type, b_key), {})
            covered_norm_keys: set[str] = set()

            # 1. All comics physically stored in this bucket
            for cid, local_rank, nkeys in local_comics_by_bucket.get((b_type, b_key), []):
                prev_r = bucket_entries.get(cid)
                if cid not in bucket_entries or prev_r is None or (local_rank is not None and local_rank < prev_r):
                    bucket_entries[cid] = local_rank
                covered_norm_keys.update(nkeys)

            # 2. Cross-bucket lookup for entries listed in this bucket's ranking.json / order.txt
            #    that were skipped during download because they already exist in year/ or an earlier day/
            for nk, r_num in sorted(rank_map.items(), key=lambda kv: kv[1]):
                if nk in covered_norm_keys:
                    continue
                cid = global_by_norm_key.get((is_private, nk))
                if cid is not None:
                    prev_r = bucket_entries.get(cid)
                    if cid not in bucket_entries or prev_r is None or r_num < prev_r:
                        bucket_entries[cid] = r_num
                    covered_norm_keys.add(nk)

        active_buckets = set(merged_buckets.keys())
        for (b_type, b_key), bucket_entries in merged_buckets.items():
            with db_session() as conn:
                conn.execute(
                    "DELETE FROM comic_rankings WHERE bucket_type = ? AND bucket_key = ?",
                    (b_type, b_key),
                )
                if bucket_entries:
                    conn.executemany(
                        "INSERT INTO comic_rankings(bucket_type, bucket_key, comic_id, rank_order) VALUES(?, ?, ?, ?)",
                        [(b_type, b_key, cid, r_val) for cid, r_val in bucket_entries.items()],
                    )

        # Clean up any removed bucket rows in comic_rankings
        with db_session() as conn:
            for row in conn.execute("SELECT DISTINCT bucket_type, bucket_key FROM comic_rankings").fetchall():
                if (row["bucket_type"], row["bucket_key"]) not in active_buckets:
                    conn.execute(
                        "DELETE FROM comic_rankings WHERE bucket_type = ? AND bucket_key = ?",
                        (row["bucket_type"], row["bucket_key"]),
                    )

        return {"skipped": False, "scanned_comics": scanned, "buckets": len(active_buckets)}
    finally:
        _comic_scan_state["running"] = False
        _comic_scan_state["last_finished"] = int(time.time())
        _comic_scan_lock.release()


def trigger_comic_scan_async() -> None:
    threading.Thread(target=scan_comics_library, daemon=True).start()
