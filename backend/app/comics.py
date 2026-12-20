import hashlib
import io
import json
import logging
import mimetypes
import re
import threading
import time
import zipfile
from pathlib import Path
from typing import Any

from .config import COMIC_ARCHIVE_EXTS, COMIC_COVERS_DIR, COMIC_ROOTS, IMAGE_EXTS
from .db import db_session

logger = logging.getLogger("vamos.cinema.comics")

_comic_scan_lock = threading.Lock()


def _natural_sort_key(text: str) -> list[Any]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", text)]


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
    try:
        now = int(time.time())
        discovered_keys: set[str] = set()
        scanned = 0

        with db_session() as conn:
            existing = {
                r["comic_key"]: dict(r)
                for r in conn.execute("SELECT id, comic_key, file_size, mtime, cover_path FROM comics").fetchall()
            }

            for root_dir, _label, is_private in COMIC_ROOTS:
                if not root_dir.exists() or not root_dir.is_dir():
                    continue

                for entry in sorted(root_dir.iterdir(), key=lambda x: _natural_sort_key(x.name)):
                    if entry.name.startswith("."):
                        continue

                    source_type = ""
                    pages: list[str] = []
                    f_size = 0
                    f_mtime = 0
                    title = entry.stem if entry.is_file() else entry.name

                    if entry.is_file() and entry.suffix.lower() in COMIC_ARCHIVE_EXTS:
                        source_type = "zip"
                        st = entry.stat()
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
                        scanned += 1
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

                    if prev:
                        conn.execute(
                            """
                            UPDATE comics
                            SET title=?, source_type=?, abs_path=?, is_private=?, page_count=?,
                                file_size=?, mtime=?, cover_path=?, pages_json=?, updated_at=?
                            WHERE id=?
                            """,
                            (
                                title, source_type, str(entry.resolve()), int(is_private), len(pages),
                                f_size, f_mtime, cover_path, json.dumps(pages, ensure_ascii=False), now, prev["id"],
                            ),
                        )
                    else:
                        conn.execute(
                            """
                            INSERT INTO comics(
                                comic_key, title, source_type, abs_path, is_private, page_count,
                                file_size, mtime, cover_path, pages_json, added_at, updated_at
                            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                comic_key, title, source_type, str(entry.resolve()), int(is_private), len(pages),
                                f_size, f_mtime, cover_path, json.dumps(pages, ensure_ascii=False), f_mtime, now,
                            ),
                        )
                    scanned += 1

            for row in conn.execute("SELECT id, comic_key FROM comics").fetchall():
                if row["comic_key"] not in discovered_keys:
                    conn.execute("DELETE FROM comics WHERE id = ?", (row["id"],))

        return {"skipped": False, "scanned_comics": scanned}
    finally:
        _comic_scan_lock.release()


def trigger_comic_scan_async() -> None:
    threading.Thread(target=scan_comics_library, daemon=True).start()
