import hashlib
import html
import io
import json
import logging
import mimetypes
import re
import threading
import time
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
    s = _unescape_text(name).strip().lower()
    for ext in (".zip", ".cbz"):
        if s.endswith(ext):
            s = s[:-len(ext)]
    return s.strip()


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
                        k = _norm_match_key(entry)
                        if k and k not in rank_map:
                            rank_map[k] = idx
                    elif isinstance(entry, dict):
                        r = int(entry.get("rank") or idx)
                        for field in ("file", "filename", "name", "title"):
                            val = entry.get(field)
                            if isinstance(val, str) and val.strip():
                                k = _norm_match_key(val)
                                if k and k not in rank_map:
                                    rank_map[k] = r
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
                        k = _norm_match_key(right)
                        if k and k not in rank_map:
                            rank_map[k] = r_num
                        continue
                k = _norm_match_key(line)
                if k and k not in rank_map:
                    rank_map[k] = seq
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
                for r in conn.execute("SELECT id, comic_key, file_size, mtime, cover_path FROM comics").fetchall()
            }

        work_items: list[tuple[Path, bool, dict[str, int]]] = []
        for root_dir, _label, is_private in COMIC_ROOTS:
            if not root_dir.exists() or not root_dir.is_dir():
                continue
            rank_map = _load_root_rank_map(root_dir)
            for entry in sorted(root_dir.iterdir(), key=lambda x: _natural_sort_key(x.name)):
                if entry.name.startswith("."):
                    continue
                if (entry.is_file() and entry.suffix.lower() in COMIC_ARCHIVE_EXTS) or entry.is_dir():
                    work_items.append((entry, is_private, rank_map))

        _comic_scan_state["total"] = len(work_items)

        for entry, is_private, rank_map in work_items:
            source_type = ""
            pages: list[str] = []
            f_size = 0
            f_mtime = 0
            title, rank_order = _resolve_comic_title_and_rank(entry.name, entry.is_file(), rank_map)

            if entry.is_file() and entry.suffix.lower() in COMIC_ARCHIVE_EXTS:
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

            comic_key = f"{'priv' if is_private else 'pub'}:{entry.resolve()}"
            discovered_keys.add(comic_key)

            prev = existing.get(comic_key)
            if (
                prev
                and prev["file_size"] == f_size
                and prev["mtime"] == f_mtime
                and prev["cover_path"]
                and Path(prev["cover_path"]).exists()
            ):
                # Always refresh title & rank_order even when ZIP bytes didn't change
                with db_session() as conn:
                    conn.execute(
                        "UPDATE comics SET title=?, rank_order=? WHERE id=?",
                        (title, rank_order, prev["id"]),
                    )
                scanned += 1
                _comic_scan_state["scanned"] = scanned
                continue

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
                    conn.execute(
                        """
                        UPDATE comics
                        SET title=?, source_type=?, abs_path=?, is_private=?, rank_order=?, page_count=?,
                            file_size=?, mtime=?, cover_path=?, pages_json=?, updated_at=?
                        WHERE id=?
                        """,
                        (
                            title, source_type, str(entry.resolve()), int(is_private), rank_order, len(pages),
                            f_size, f_mtime, cover_path, json.dumps(pages, ensure_ascii=False), now, prev["id"],
                        ),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO comics(
                            comic_key, title, source_type, abs_path, is_private, rank_order, page_count,
                            file_size, mtime, cover_path, pages_json, added_at, updated_at
                        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            comic_key, title, source_type, str(entry.resolve()), int(is_private), rank_order, len(pages),
                            f_size, f_mtime, cover_path, json.dumps(pages, ensure_ascii=False), f_mtime, now,
                        ),
                    )
            scanned += 1
            _comic_scan_state["scanned"] = scanned

        with db_session() as conn:
            for row in conn.execute("SELECT id, comic_key FROM comics").fetchall():
                if row["comic_key"] not in discovered_keys:
                    conn.execute("DELETE FROM comics WHERE id = ?", (row["id"],))

        return {"skipped": False, "scanned_comics": scanned}
    finally:
        _comic_scan_state["running"] = False
        _comic_scan_state["last_finished"] = int(time.time())
        _comic_scan_lock.release()


def trigger_comic_scan_async() -> None:
    threading.Thread(target=scan_comics_library, daemon=True).start()
