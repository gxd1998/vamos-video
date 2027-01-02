import hashlib
import json
import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Optional

from .config import (
    IMAGE_EXTS,
    LIB_BY_FOLDER,
    LIB_BY_KEY,
    MEDIA_ROOT,
    SUBTITLE_EXTS,
    THUMBS_DIR,
    VIDEO_EXTS,
    LibraryDef,
)
from .db import db_session

logger = logging.getLogger("vamos.cinema.scanner")

_scan_lock = threading.Lock()
_scan_status: dict[str, Any] = {
    "running": False,
    "last_finished_at": 0,
    "scanned_items": 0,
    "scanned_files": 0,
    "thumbs_generated": 0,
    "last_error": "",
}


def get_scan_status() -> dict[str, Any]:
    return dict(_scan_status)


def _clean_item_title(folder_name: str, kind: str) -> tuple[str, Optional[int]]:
    name = folder_name.strip()
    year: Optional[int] = None
    ym = re.search(r"(?:^|[\s.(\[（])((?:19|20)\d{2})(?:$|[\s.)\]）])", name)
    if ym:
        y = int(ym.group(1))
        if 1920 <= y <= 2035:
            year = y

    if kind == "clip":
        return name, year

    # For movies/anime like "加勒比海盗1：黑珍珠号的诅咒.Pirates.of.the.Caribbean.2003.BluRay..."
    # If there's a leading CJK title before ".<ASCII>" release tags, keep the clean CJK title.
    cjk_prefix = re.match(r"^([\u4e00-\u9fff0-9：:·\-—\s（）()《》！!？?]+?)(?:\.[A-Za-z]|\s*\((?:19|20)\d{2}\)|\s+(?:1080|2160|720|4K|BD|WEB|BluRay))", name, re.IGNORECASE)
    if cjk_prefix:
        cleaned = cjk_prefix.group(1).strip(" .-")
        if len(cleaned) >= 2:
            return cleaned, year

    # Strip common resolution/release tags
    cleaned = re.sub(
        r"[\s.]*(?:2160p|1080p|720p|4K|BluRay|BDRip|WEB-DL|WEBRip|REMUX|x264|x265|H\.?264|H\.?265|HEVC|10bit|AAC|AC3|DTS|CR|MNHD-FRDS).*$",
        "",
        name,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\s*[\(\[（](?:19|20)\d{2}[\)\]）]\s*", " ", cleaned)
    cleaned = cleaned.replace(".", " ").strip(" -_")
    return cleaned or name, year


def _parse_episode(file_name: str, kind: str, fallback_idx: int) -> tuple[int, int, str]:
    stem = Path(file_name).stem

    # S03E01 / s3e12
    m = re.search(r"[Ss](\d{1,2})[Ee](\d{1,4})", stem)
    if m:
        s_num, e_num = int(m.group(1)), int(m.group(2))
        return s_num, e_num, f"第 {e_num:02d} 集"

    # EP01 / E01 / 第01集 / 第1话
    m = re.search(r"(?:第\s*(\d{1,4})\s*[集话話]|[Ee][Pp]?(\d{1,4})(?!\d))", stem)
    if m:
        e_num = int(m.group(1) or m.group(2))
        return 1, e_num, f"第 {e_num:02d} 集"

    # Multi-part clips like xxx_1.mp4, xxx-cd2.mp4
    m = re.search(r"(?:[_\-\s](?:cd|part|pt)?(\d{1,2}))$", stem, re.IGNORECASE)
    if m and kind == "clip":
        p_num = int(m.group(1))
        return 1, p_num, f"第 {p_num} 段"

    if kind == "movie":
        return 1, fallback_idx, "正片" if fallback_idx == 1 else f"正片 {fallback_idx}"

    # Strip site prefixes like hhd800.com@
    clean = re.sub(r"^[A-Za-z0-9._-]+@", "", stem)
    return 1, fallback_idx, clean or f"视频 {fallback_idx}"


def _probe_video(path: Path) -> dict[str, Any]:
    cmd = [
        "ffprobe",
        "-v", "error",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=20, check=False)
        if res.returncode != 0 or not res.stdout.strip():
            return {}
        data = json.loads(res.stdout)
    except Exception as exc:
        logger.warning("ffprobe failed for %s: %s", path, exc)
        return {}

    fmt = data.get("format") or {}
    duration = float(fmt.get("duration") or 0)
    streams = data.get("streams") or []

    video_codec = ""
    video_profile = ""
    width = 0
    height = 0
    audio_streams: list[dict[str, Any]] = []
    sub_streams: list[dict[str, Any]] = []

    for st in streams:
        ctype = st.get("codec_type")
        tags = st.get("tags") or {}
        lang = tags.get("language") or tags.get("LANGUAGE") or ""
        title = tags.get("title") or tags.get("TITLE") or ""
        idx = st.get("index")
        cname = (st.get("codec_name") or "").lower()

        if ctype == "video" and not video_codec and cname not in ("mjpeg", "png", "bmp"):
            video_codec = cname
            video_profile = st.get("profile") or ""
            width = int(st.get("width") or 0)
            height = int(st.get("height") or 0)
        elif ctype == "audio":
            audio_streams.append(
                {
                    "index": idx,
                    "order": len(audio_streams),
                    "codec": cname,
                    "channels": int(st.get("channels") or 0),
                    "language": lang,
                    "title": title,
                }
            )
        elif ctype == "subtitle":
            is_text = cname in ("subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text")
            sub_streams.append(
                {
                    "index": idx,
                    "order": len(sub_streams),
                    "codec": cname,
                    "language": lang,
                    "title": title,
                    "is_text": is_text,
                }
            )

    audio_codec = audio_streams[0]["codec"] if audio_streams else ""
    ext = path.suffix.lower().lstrip(".")

    web_direct = int(
        ext in ("mp4", "m4v", "webm")
        and video_codec in ("h264", "vp8", "vp9", "av1")
        and audio_codec in ("aac", "mp3", "opus", "vorbis", "")
    )
    web_remux = int(
        not web_direct
        and video_codec == "h264"
        and audio_codec in ("aac", "mp3", "")
    )

    return {
        "duration": duration,
        "width": width,
        "height": height,
        "video_codec": video_codec,
        "video_profile": video_profile,
        "audio_codec": audio_codec,
        "container": ext,
        "web_direct": web_direct,
        "web_remux": web_remux,
        "streams": {"audio": audio_streams, "subtitles": sub_streams},
    }


def list_custom_libraries(only_enabled: bool = False) -> list[dict[str, Any]]:
    sql = "SELECT * FROM media_libraries"
    if only_enabled:
        sql += " WHERE enabled = 1"
    sql += " ORDER BY sort_order ASC, id ASC"
    with db_session() as conn:
        rows = conn.execute(sql).fetchall()
    return [dict(r) for r in rows]


def get_all_library_meta() -> dict[str, dict[str, Any]]:
    """Merge built-in MEDIA_ROOT libraries with admin-configured custom media_libraries."""
    meta: dict[str, dict[str, Any]] = {}
    for idx, ld in enumerate(LIB_BY_KEY.values()):
        meta[ld.key] = {
            "key": ld.key,
            "label": ld.label,
            "kind": ld.kind,
            "is_private": bool(ld.is_private),
            "root_path": str(MEDIA_ROOT / ld.folder),
            "enabled": True,
            "is_builtin": True,
            "sort_order": idx,
        }
    for row in list_custom_libraries(only_enabled=False):
        meta[row["lib_key"]] = {
            "id": int(row["id"]),
            "key": row["lib_key"],
            "label": row["label"],
            "kind": row["kind"] or "movie",
            "is_private": bool(row["is_private"]),
            "root_path": row["root_path"],
            "enabled": bool(row["enabled"]),
            "is_builtin": False,
            "sort_order": int(row["sort_order"] or 100),
        }
    return meta


def resolve_media_path(rel_path: str) -> Optional[Path]:
    """Safely resolve a stored rel_path (either under MEDIA_ROOT or a custom lib:<key>/... directory)."""
    if not rel_path:
        return None
    if rel_path.startswith("lib:"):
        rest = rel_path[4:]
        if "/" not in rest:
            return None
        lib_key, inner_rel = rest.split("/", 1)
        with db_session() as conn:
            row = conn.execute(
                "SELECT root_path FROM media_libraries WHERE lib_key = ?",
                (lib_key,),
            ).fetchone()
        if not row or not row["root_path"]:
            return None
        root = Path(row["root_path"]).resolve()
        candidate = (root / inner_rel).resolve()
        try:
            if not candidate.is_relative_to(root):
                return None
        except AttributeError:
            if not str(candidate).startswith(str(root)):
                return None
        return candidate if candidate.exists() else None

    root = MEDIA_ROOT.resolve()
    candidate = (root / rel_path).resolve()
    try:
        if not candidate.is_relative_to(root):
            return None
    except AttributeError:
        if not str(candidate).startswith(str(root)):
            return None
    return candidate if candidate.exists() else None


def _find_external_subs(
    video_path: Path,
    all_subs_in_dir: list[Path],
    single_video_in_dir: bool,
    base_root: Path = MEDIA_ROOT,
    rel_prefix: str = "",
) -> list[dict[str, str]]:
    stem = video_path.stem.lower()
    matched: list[Path] = []
    for sp in all_subs_in_dir:
        s_stem = sp.stem.lower()
        if s_stem == stem or s_stem.startswith(stem + ".") or s_stem.startswith(stem + "_"):
            matched.append(sp)
    if not matched and single_video_in_dir:
        matched = list(all_subs_in_dir)
    elif not matched:
        # Try matching code prefix stripped of domain@
        bare = re.sub(r"^[a-z0-9._-]+@", "", stem)
        for sp in all_subs_in_dir:
            s_bare = re.sub(r"^[a-z0-9._-]+@", "", sp.stem.lower())
            if s_bare == bare or s_bare.startswith(bare + "."):
                matched.append(sp)

    results: list[dict[str, str]] = []
    for i, sp in enumerate(sorted(set(matched), key=lambda p: p.name)):
        rel = f"{rel_prefix}{sp.relative_to(base_root).as_posix()}"
        low = sp.name.lower()
        lang = "zh" if any(k in low for k in (".zh", "chs", "cht", "cn", "中")) else "und"
        label = "中文字幕" if lang == "zh" else sp.stem
        if len(matched) > 1:
            suffix_hint = sp.stem[len(video_path.stem):].strip("._- ")
            if suffix_hint:
                label = f"{label} ({suffix_hint})" if lang == "zh" else suffix_hint
        results.append(
            {
                "key": f"ext_{i}",
                "rel_path": rel,
                "name": sp.name,
                "language": lang,
                "label": label,
            }
        )
    return results


def _find_local_cover(folder: Path) -> str:
    imgs = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS]
    if not imgs:
        return ""
    priority = ("poster", "cover", "folder", "fanart", "thumb")
    imgs.sort(
        key=lambda p: (
            next((i for i, kw in enumerate(priority) if kw in p.stem.lower()), 99),
            p.name.lower(),
        )
    )
    return str(imgs[0])


def generate_thumbnail(video_path: Path, duration: float) -> str:
    THUMBS_DIR.mkdir(parents=True, exist_ok=True)
    key = hashlib.md5(f"{video_path}:{video_path.stat().st_size}".encode("utf-8")).hexdigest()
    out_path = THUMBS_DIR / f"{key}.jpg"
    if out_path.exists() and out_path.stat().st_size > 1000:
        return str(out_path)

    seek_sec = max(5.0, min(duration * 0.14, 180.0)) if duration > 30 else max(1.0, duration * 0.3)
    cmd = [
        "ffmpeg",
        "-y",
        "-v", "error",
        "-ss", f"{seek_sec:.2f}",
        "-i", str(video_path),
        "-frames:v", "1",
        "-vf", "scale=720:-2",
        "-q:v", "4",
        str(out_path),
    ]
    try:
        subprocess.run(cmd, capture_output=True, timeout=25, check=False)
        if out_path.exists() and out_path.stat().st_size > 500:
            return str(out_path)
    except Exception as exc:
        logger.warning("Thumbnail generation failed for %s: %s", video_path, exc)
    return ""


def _resolve_library(top_dir: Path) -> LibraryDef:
    known = LIB_BY_FOLDER.get(top_dir.name.lower())
    if known:
        return known
    return LibraryDef(
        key=top_dir.name.lower(),
        folder=top_dir.name,
        label=top_dir.name,
        kind="movie",
        is_private=False,
    )


def _scan_single_library_dir(
    conn: Any,
    lib: LibraryDef,
    top_dir: Path,
    base_root: Path,
    rel_prefix: str,
    existing_files: dict[str, dict[str, Any]],
    discovered_item_keys: set[str],
    discovered_file_rels: set[str],
    thumb_jobs: list[tuple[int, int, Path, float, bool]],
    generate_thumbs: bool,
    now: int,
) -> None:
    # Collect groups: each immediate subdirectory containing videos is one item;
    # any loose video directly under top_dir becomes its own item.
    item_groups: list[tuple[str, Path, list[Path]]] = []
    try:
        entries = sorted(top_dir.iterdir(), key=lambda p: p.name.lower())
    except OSError as exc:
        logger.warning("Cannot read directory %s: %s", top_dir, exc)
        return

    loose_stem_counts: dict[str, int] = {}
    for entry in entries:
        if not entry.name.startswith(".") and entry.is_file() and entry.suffix.lower() in VIDEO_EXTS:
            k = entry.stem.lower()
            loose_stem_counts[k] = loose_stem_counts.get(k, 0) + 1

    for entry in entries:
        if entry.name.startswith("."):
            continue
        if entry.is_dir():
            vids = [
                p for p in entry.rglob("*")
                if p.is_file() and p.suffix.lower() in VIDEO_EXTS
            ]
            if vids:
                item_groups.append((entry.name, entry, sorted(vids, key=lambda p: p.name.lower())))
        elif entry.is_file() and entry.suffix.lower() in VIDEO_EXTS:
            gname = entry.name if loose_stem_counts.get(entry.stem.lower(), 0) > 1 else entry.stem
            item_groups.append((gname, top_dir, [entry]))

    for group_name, group_dir, video_paths in item_groups:
        folder_rel = f"{rel_prefix}{group_dir.relative_to(base_root).as_posix()}"
        item_key = f"{lib.key}:{group_name}"
        discovered_item_keys.add(item_key)

        title, year = _clean_item_title(group_name, lib.kind)
        local_cover = _find_local_cover(group_dir) if group_dir != top_dir else ""
        cover_aspect = "poster" if (lib.kind in ("movie", "series") and local_cover) else "wide"
        latest_mtime = max(int(p.stat().st_mtime) for p in video_paths)

        existing_item = conn.execute(
            "SELECT id, is_manual_meta, cover_path, cover_aspect FROM media_items WHERE item_key = ?",
            (item_key,),
        ).fetchone()

        if existing_item:
            item_id = existing_item["id"]
            if not existing_item["is_manual_meta"]:
                cover_to_use = existing_item["cover_path"] or local_cover
                aspect_to_use = existing_item["cover_aspect"] if existing_item["cover_path"] else cover_aspect
                conn.execute(
                    """
                    UPDATE media_items
                    SET library_key=?, kind=?, is_private=?, title=?, year=?,
                        folder_rel=?, cover_path=?, cover_aspect=?, updated_at=?
                    WHERE id=?
                    """,
                    (
                        lib.key, lib.kind, int(lib.is_private), title, year,
                        folder_rel, cover_to_use, aspect_to_use, now, item_id,
                    ),
                )
            else:
                conn.execute(
                    "UPDATE media_items SET library_key=?, is_private=?, folder_rel=?, updated_at=? WHERE id=?",
                    (lib.key, int(lib.is_private), folder_rel, now, item_id),
                )
        else:
            cur = conn.execute(
                """
                INSERT INTO media_items(
                    item_key, library_key, kind, is_private, title, original_title,
                    year, folder_rel, cover_path, cover_aspect, added_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item_key, lib.key, lib.kind, int(lib.is_private), title, group_name,
                    year, folder_rel, local_cover, cover_aspect, latest_mtime, now,
                ),
            )
            item_id = int(cur.lastrowid)

        # Discover subtitles in the group directory
        subs_by_dir: dict[Path, list[Path]] = {}
        for vp in video_paths:
            parent = vp.parent
            if parent not in subs_by_dir:
                subs_by_dir[parent] = [
                    sp for sp in parent.iterdir()
                    if sp.is_file() and sp.suffix.lower() in SUBTITLE_EXTS
                ]

        parsed_entries = []
        for idx, vp in enumerate(video_paths, start=1):
            s_num, e_num, ep_title = _parse_episode(vp.name, lib.kind, idx)
            parsed_entries.append((s_num, e_num, vp.name.lower(), ep_title, vp))
        parsed_entries.sort(key=lambda x: (x[0], x[1], x[2]))

        total_dur = 0.0
        item_has_cover = bool(
            (existing_item and existing_item["cover_path"] and Path(existing_item["cover_path"]).exists())
            or (local_cover and Path(local_cover).exists())
        )

        for order_i, (s_num, e_num, _, ep_title, vp) in enumerate(parsed_entries, start=1):
            rel_path = f"{rel_prefix}{vp.relative_to(base_root).as_posix()}"
            discovered_file_rels.add(rel_path)
            st = vp.stat()
            f_size = st.st_size
            f_mtime = int(st.st_mtime)

            sibling_vids = sum(1 for other in video_paths if other.parent == vp.parent)
            ext_subs = _find_external_subs(
                vp,
                subs_by_dir[vp.parent],
                sibling_vids == 1,
                base_root=base_root,
                rel_prefix=rel_prefix,
            )

            prev = existing_files.get(rel_path)
            if prev and prev["file_size"] == f_size and prev["mtime"] == f_mtime:
                file_id = prev["id"]
                row = conn.execute(
                    "SELECT duration, thumb_path FROM media_files WHERE id = ?",
                    (file_id,),
                ).fetchone()
                dur = float(row["duration"] or 0)
                thumb_p = row["thumb_path"] or ""
                conn.execute(
                    """
                    UPDATE media_files
                    SET item_id=?, episode_title=?, season_num=?, episode_num=?, ext_subs_json=?
                    WHERE id=?
                    """,
                    (item_id, ep_title, s_num, e_num, json.dumps(ext_subs, ensure_ascii=False), file_id),
                )
            else:
                probe = _probe_video(vp)
                dur = float(probe.get("duration") or 0)
                thumb_p = ""
                if prev:
                    file_id = prev["id"]
                    conn.execute(
                        """
                        UPDATE media_files
                        SET item_id=?, file_name=?, episode_title=?, season_num=?, episode_num=?,
                            file_size=?, mtime=?, duration=?, width=?, height=?,
                            video_codec=?, video_profile=?, audio_codec=?, container=?,
                            web_direct=?, web_remux=?, streams_json=?, ext_subs_json=?
                        WHERE id=?
                        """,
                        (
                            item_id, vp.name, ep_title, s_num, e_num,
                            f_size, f_mtime, dur, probe.get("width", 0), probe.get("height", 0),
                            probe.get("video_codec", ""), probe.get("video_profile", ""),
                            probe.get("audio_codec", ""), probe.get("container", ""),
                            probe.get("web_direct", 0), probe.get("web_remux", 0),
                            json.dumps(probe.get("streams", {}), ensure_ascii=False),
                            json.dumps(ext_subs, ensure_ascii=False),
                            file_id,
                        ),
                    )
                else:
                    cur_f = conn.execute(
                        """
                        INSERT INTO media_files(
                            item_id, rel_path, file_name, episode_title, season_num, episode_num,
                            file_size, mtime, duration, width, height,
                            video_codec, video_profile, audio_codec, container,
                            web_direct, web_remux, streams_json, ext_subs_json
                        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            item_id, rel_path, vp.name, ep_title, s_num, e_num,
                            f_size, f_mtime, dur, probe.get("width", 0), probe.get("height", 0),
                            probe.get("video_codec", ""), probe.get("video_profile", ""),
                            probe.get("audio_codec", ""), probe.get("container", ""),
                            probe.get("web_direct", 0), probe.get("web_remux", 0),
                            json.dumps(probe.get("streams", {}), ensure_ascii=False),
                            json.dumps(ext_subs, ensure_ascii=False),
                        ),
                    )
                    file_id = int(cur_f.lastrowid)

            total_dur += dur
            _scan_status["scanned_files"] += 1

            need_thumb = (not thumb_p) or (not Path(thumb_p).exists())
            if generate_thumbs and need_thumb:
                thumb_jobs.append((item_id, file_id, vp, dur, (order_i == 1 and not item_has_cover)))

        conn.execute(
            "UPDATE media_items SET file_count=?, total_duration=? WHERE id=?",
            (len(parsed_entries), total_dur, item_id),
        )
        _scan_status["scanned_items"] += 1


def scan_media_library(generate_thumbs: bool = True) -> dict[str, Any]:
    if not _scan_lock.acquire(blocking=False):
        return {"skipped": True, "status": get_scan_status()}

    _scan_status["running"] = True
    _scan_status["last_error"] = ""
    _scan_status["scanned_items"] = 0
    _scan_status["scanned_files"] = 0
    _scan_status["thumbs_generated"] = 0

    try:
        custom_libs = list_custom_libraries(only_enabled=True)
        custom_resolved_roots: set[Path] = set()
        for cl in custom_libs:
            try:
                custom_resolved_roots.add(Path(cl["root_path"]).resolve())
            except OSError:
                pass

        if not MEDIA_ROOT.exists() and not custom_libs:
            raise FileNotFoundError(f"MEDIA_ROOT not found: {MEDIA_ROOT}")

        now = int(time.time())
        discovered_item_keys: set[str] = set()
        discovered_file_rels: set[str] = set()
        unmounted_custom_keys: set[str] = set()
        thumb_jobs: list[tuple[int, int, Path, float, bool]] = []

        with db_session() as conn:
            existing_files = {
                row["rel_path"]: dict(row)
                for row in conn.execute("SELECT id, rel_path, file_size, mtime, thumb_path FROM media_files").fetchall()
            }

            # 1. Scan built-in MEDIA_ROOT subfolders (skipping any folder claimed by a custom library)
            if MEDIA_ROOT.exists():
                for top_dir in sorted(MEDIA_ROOT.iterdir(), key=lambda p: p.name.lower()):
                    if not top_dir.is_dir() or top_dir.name.startswith("."):
                        continue
                    try:
                        if top_dir.resolve() in custom_resolved_roots:
                            continue
                    except OSError:
                        pass
                    lib = _resolve_library(top_dir)
                    _scan_single_library_dir(
                        conn=conn,
                        lib=lib,
                        top_dir=top_dir,
                        base_root=MEDIA_ROOT,
                        rel_prefix="",
                        existing_files=existing_files,
                        discovered_item_keys=discovered_item_keys,
                        discovered_file_rels=discovered_file_rels,
                        thumb_jobs=thumb_jobs,
                        generate_thumbs=generate_thumbs,
                        now=now,
                    )

            # 2. Scan enabled custom media_libraries directories
            for cl in custom_libs:
                croot = Path(cl["root_path"])
                if not croot.is_dir():
                    logger.warning("Custom media library directory unavailable, skipping cleanup: %s (%s)", cl["label"], croot)
                    unmounted_custom_keys.add(cl["lib_key"])
                    continue
                clib = LibraryDef(
                    key=cl["lib_key"],
                    folder=croot.name,
                    label=cl["label"],
                    kind=cl["kind"] or "movie",
                    is_private=bool(cl["is_private"]),
                )
                _scan_single_library_dir(
                    conn=conn,
                    lib=clib,
                    top_dir=croot,
                    base_root=croot,
                    rel_prefix=f"lib:{cl['lib_key']}/",
                    existing_files=existing_files,
                    discovered_item_keys=discovered_item_keys,
                    discovered_file_rels=discovered_file_rels,
                    thumb_jobs=thumb_jobs,
                    generate_thumbs=generate_thumbs,
                    now=now,
                )

            # Remove stale files and items that no longer exist on disk (preserving temporarily unmounted custom drives)
            for row in conn.execute("SELECT id, rel_path FROM media_files").fetchall():
                rp = row["rel_path"]
                if rp in discovered_file_rels:
                    continue
                if rp.startswith("lib:"):
                    lk = rp[4:].split("/", 1)[0]
                    if lk in unmounted_custom_keys:
                        continue
                conn.execute("DELETE FROM media_files WHERE id = ?", (row["id"],))
            for row in conn.execute("SELECT id, item_key, library_key FROM media_items").fetchall():
                if row["item_key"] in discovered_item_keys:
                    continue
                if row["library_key"] in unmounted_custom_keys:
                    continue
                conn.execute("DELETE FROM media_items WHERE id = ?", (row["id"],))

        # Generate missing thumbnails outside the main DB transaction
        if generate_thumbs and thumb_jobs:
            for item_id, file_id, vp, dur, set_item_cover in thumb_jobs:
                thumb = generate_thumbnail(vp, dur)
                if thumb:
                    with db_session() as conn:
                        conn.execute("UPDATE media_files SET thumb_path=? WHERE id=?", (thumb, file_id))
                        if set_item_cover:
                            conn.execute(
                                "UPDATE media_items SET cover_path=?, cover_aspect='wide' WHERE id=? AND (cover_path='' OR cover_path IS NULL)",
                                (thumb, item_id),
                            )
                    _scan_status["thumbs_generated"] += 1

        _scan_status["last_finished_at"] = int(time.time())
        return {"skipped": False, "status": get_scan_status()}
    except Exception as exc:
        logger.exception("Media scan failed")
        _scan_status["last_error"] = str(exc)
        return {"skipped": False, "error": str(exc), "status": get_scan_status()}
    finally:
        _scan_status["running"] = False
        _scan_lock.release()


def trigger_scan_async(generate_thumbs: bool = True) -> bool:
    if _scan_status["running"]:
        return False
    t = threading.Thread(target=scan_media_library, kwargs={"generate_thumbs": generate_thumbs}, daemon=True)
    t.start()
    return True
