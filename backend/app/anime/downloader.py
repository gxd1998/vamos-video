import asyncio
import datetime
import logging
import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, Optional

from ..config import (
    ANIME_CACHE_DIR,
    ANIME_CACHE_MAX_BYTES,
    ANIME_CACHE_MAX_GB,
    ANIME_CACHE_TARGET_BYTES,
    ANIME_CACHE_TARGET_GB,
    CLASH_PROXY_URL,
)
from ..db import db_session, get_setting
from . import bangumi, rules
from .sniffer import get_captured_playlist, sniffer

logger = logging.getLogger("vamos.anime.downloader")

MAX_CONCURRENT_DOWNLOADS = 2


def is_auto_cache_on_watch_enabled() -> bool:
    with db_session() as conn:
        return get_setting(conn, "anime_auto_cache_on_watch", "1") != "0"


def touch_cache_task_access(task_id: int) -> None:
    try:
        with db_session() as conn:
            conn.execute(
                "UPDATE anime_cache_tasks SET last_accessed_at = ? WHERE id = ?",
                (int(time.time()), int(task_id)),
            )
    except Exception:
        pass


def enforce_cache_quota(exclude_task_id: Optional[int] = None) -> dict[str, Any]:
    """If ANIME_CACHE_DIR exceeds ANIME_CACHE_MAX_BYTES (100GB), evict oldest cached files (LRU) down to TARGET (90GB)."""
    ANIME_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    now = int(time.time())
    disk_files: list[tuple[Path, int, int]] = []
    total_bytes = 0
    for root, _, files in os.walk(ANIME_CACHE_DIR):
        for fn in files:
            if not fn.endswith(".mp4") or fn.endswith(".part.mp4"):
                continue
            fp = Path(root) / fn
            try:
                st = fp.stat()
                total_bytes += st.st_size
                disk_files.append((fp.resolve(), int(st.st_size), int(st.st_mtime)))
            except OSError:
                pass

    if total_bytes <= ANIME_CACHE_MAX_BYTES:
        return {"evicted": 0, "freed_bytes": 0, "remaining_bytes": total_bytes}

    with db_session() as conn:
        rows = conn.execute("SELECT id, status, file_path, last_accessed_at, updated_at, created_at FROM anime_cache_tasks").fetchall()
    by_path: dict[str, dict[str, Any]] = {}
    for r in rows:
        if r["file_path"]:
            try:
                by_path[str(Path(r["file_path"]).resolve())] = dict(r)
            except Exception:
                pass

    # Build eviction candidates sorted strictly oldest-first (Option B: uniform LRU across manual & auto caches)
    candidates: list[tuple[int, Path, int, Optional[int]]] = []
    for fp, size, mtime in disk_files:
        row = by_path.get(str(fp))
        tid = int(row["id"]) if row else None
        if exclude_task_id is not None and tid == int(exclude_task_id):
            continue
        if row and row["status"] in ("pending", "resolving", "downloading"):
            continue
        eff_ts = mtime
        if row:
            eff_ts = max(int(row.get("last_accessed_at") or 0), int(row.get("updated_at") or 0), int(row.get("created_at") or 0), mtime)
        # Protect files actively touched within the last 10 minutes
        if now - eff_ts < 600:
            continue
        candidates.append((eff_ts, fp, size, tid))

    candidates.sort(key=lambda x: x[0])

    evicted = 0
    freed = 0
    deleted_tids: list[int] = []
    for _ts, fp, size, tid in candidates:
        if total_bytes <= ANIME_CACHE_TARGET_BYTES:
            break
        try:
            if fp.is_file():
                fp.unlink()
            parent = fp.parent
            if parent != ANIME_CACHE_DIR and parent.is_dir() and not any(parent.iterdir()):
                parent.rmdir()
            total_bytes -= size
            freed += size
            evicted += 1
            if tid is not None:
                deleted_tids.append(tid)
        except OSError as exc:
            logger.warning("Cache quota eviction failed for %s: %s", fp, exc)

    if deleted_tids:
        with db_session() as conn:
            conn.executemany("DELETE FROM anime_cache_tasks WHERE id = ?", [(t,) for t in deleted_tids])

    if evicted:
        logger.info(
            "AnimeFlow cache quota enforced (>%dGB): evicted %d oldest files, freed %.2f GB, remaining %.2f GB",
            ANIME_CACHE_MAX_GB,
            evicted,
            freed / (1024 ** 3),
            total_bytes / (1024 ** 3),
        )
    return {"evicted": evicted, "freed_bytes": freed, "remaining_bytes": total_bytes}


def _safe_folder_name(title: str, subject_id: int) -> str:
    clean = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", (title or "").strip()).strip(". ")
    clean = clean[:60] or f"anime_{subject_id}"
    return f"{subject_id}_{clean}"


def _format_ep_code(ep_sort: float) -> str:
    if float(ep_sort).is_integer():
        return f"EP{int(ep_sort):02d}"
    return f"EP{ep_sort:g}"


def get_cached_task_for_episode(subject_id: int, ep_sort: float) -> Optional[dict[str, Any]]:
    with db_session() as conn:
        row = conn.execute(
            "SELECT * FROM anime_cache_tasks WHERE subject_id = ? AND ABS(ep_sort - ?) < 0.01",
            (subject_id, float(ep_sort)),
        ).fetchone()
    if not row:
        return None
    d = dict(row)
    if d["status"] == "done":
        p = Path(d["file_path"])
        if not p.is_file() or p.stat().st_size < 10_000:
            return None
    return d


def list_cache_tasks(subject_id: Optional[int] = None) -> list[dict[str, Any]]:
    with db_session() as conn:
        if subject_id is not None:
            rows = conn.execute(
                "SELECT * FROM anime_cache_tasks WHERE subject_id = ? ORDER BY ep_sort ASC",
                (subject_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM anime_cache_tasks ORDER BY updated_at DESC, id DESC LIMIT 300"
            ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        if d["status"] == "done" and d["file_path"]:
            p = Path(d["file_path"])
            d["file_exists"] = p.is_file()
        else:
            d["file_exists"] = False
        out.append(d)
    return out


def get_cache_disk_stats() -> dict[str, Any]:
    ANIME_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    total_bytes = 0
    file_count = 0
    for root, _, files in os.walk(ANIME_CACHE_DIR):
        for fn in files:
            if fn.endswith(".mp4") and not fn.endswith(".part.mp4"):
                fp = Path(root) / fn
                try:
                    total_bytes += fp.stat().st_size
                    file_count += 1
                except OSError:
                    pass
    try:
        du = shutil.disk_usage(ANIME_CACHE_DIR)
        disk_free = du.free
        disk_total = du.total
    except OSError:
        disk_free = 0
        disk_total = 0
    return {
        "cache_dir": str(ANIME_CACHE_DIR),
        "cached_bytes": total_bytes,
        "cached_files": file_count,
        "max_bytes": ANIME_CACHE_MAX_BYTES,
        "max_gb": ANIME_CACHE_MAX_GB,
        "target_gb": ANIME_CACHE_TARGET_GB,
        "auto_cache_on_watch": is_auto_cache_on_watch_enabled(),
        "disk_free_bytes": disk_free,
        "disk_total_bytes": disk_total,
    }


class AnimeCacheManager:
    def __init__(self) -> None:
        self._queue: asyncio.Queue[int] = asyncio.Queue()
        self._workers: list[asyncio.Task[Any]] = []
        self._running_procs: dict[int, asyncio.subprocess.Process] = {}
        self._cancelled_ids: set[int] = set()
        self._started = False

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        # Reset any stuck downloading tasks from a previous crash back to pending
        with db_session() as conn:
            conn.execute(
                "UPDATE anime_cache_tasks SET status='pending', progress_pct=0, error_msg='' "
                "WHERE status IN ('resolving', 'downloading')"
            )
            pending = conn.execute(
                "SELECT id FROM anime_cache_tasks WHERE status = 'pending' ORDER BY created_at ASC"
            ).fetchall()
        for r in pending:
            self._queue.put_nowait(int(r["id"]))
        for i in range(MAX_CONCURRENT_DOWNLOADS):
            self._workers.append(asyncio.create_task(self._worker_loop(i)))
        # Opportunistically enforce 100GB quota on startup in background
        asyncio.create_task(asyncio.to_thread(enforce_cache_quota))
        logger.info("AnimeCacheManager started (%d workers, %d queued)", MAX_CONCURRENT_DOWNLOADS, len(pending))

    async def stop(self) -> None:
        for proc in list(self._running_procs.values()):
            try:
                proc.kill()
            except Exception:
                pass
        for t in self._workers:
            t.cancel()
        await asyncio.gather(*self._workers, return_exceptions=True)
        self._workers.clear()
        self._started = False

    def enqueue(
        self,
        *,
        subject_id: int,
        subject_title: str,
        ep_sort: float,
        ep_title: str = "",
        source_key: str = "",
        requested_by: int = 1,
        episode_url: str = "",
        duration_sec: float = 0.0,
    ) -> dict[str, Any]:
        now = int(time.time())
        with db_session() as conn:
            existing = conn.execute(
                "SELECT * FROM anime_cache_tasks WHERE subject_id = ? AND ABS(ep_sort - ?) < 0.01",
                (subject_id, float(ep_sort)),
            ).fetchone()
            if existing:
                tid = int(existing["id"])
                if existing["status"] == "done" and existing["file_path"] and Path(existing["file_path"]).is_file():
                    conn.execute("UPDATE anime_cache_tasks SET last_accessed_at=? WHERE id=?", (now, tid))
                    return dict(existing)
                if existing["status"] in ("pending", "resolving", "downloading"):
                    if duration_sec > 30:
                        self._hint_durations[tid] = float(duration_sec)
                    return dict(existing)
                conn.execute(
                    """
                    UPDATE anime_cache_tasks
                    SET subject_title=?, ep_title=?, source_key=?, status='pending',
                        progress_pct=0, error_msg='', requested_by=?, last_accessed_at=?, updated_at=?
                    WHERE id=?
                    """,
                    (subject_title, ep_title, source_key, requested_by, now, now, tid),
                )
            else:
                cur = conn.execute(
                    """
                    INSERT INTO anime_cache_tasks(
                        subject_id, subject_title, ep_sort, ep_title, source_key,
                        status, progress_pct, requested_by, last_accessed_at, created_at, updated_at
                    ) VALUES(?, ?, ?, ?, ?, 'pending', 0, ?, ?, ?, ?)
                    """,
                    (subject_id, subject_title, float(ep_sort), ep_title, source_key, requested_by, now, now, now),
                )
                tid = int(cur.lastrowid)
            row = conn.execute("SELECT * FROM anime_cache_tasks WHERE id = ?", (tid,)).fetchone()

        self._cancelled_ids.discard(tid)
        if episode_url:
            self._hint_urls[tid] = episode_url
        if duration_sec > 30:
            self._hint_durations[tid] = float(duration_sec)
        self._queue.put_nowait(tid)
        return dict(row)

    _hint_urls: dict[int, str] = {}
    _hint_durations: dict[int, float] = {}

    def cancel_task(self, task_id: int) -> None:
        self._cancelled_ids.add(task_id)
        proc = self._running_procs.get(task_id)
        if proc and proc.returncode is None:
            try:
                proc.kill()
            except Exception:
                pass
        with db_session() as conn:
            conn.execute(
                "UPDATE anime_cache_tasks SET status='cancelled', error_msg='已取消', updated_at=? WHERE id=?",
                (int(time.time()), task_id),
            )

    def delete_task(self, task_id: int) -> None:
        self.cancel_task(task_id)
        with db_session() as conn:
            row = conn.execute("SELECT file_path FROM anime_cache_tasks WHERE id = ?", (task_id,)).fetchone()
            conn.execute("DELETE FROM anime_cache_tasks WHERE id = ?", (task_id,))
        if row and row["file_path"]:
            fp = Path(row["file_path"])
            try:
                if fp.is_file():
                    fp.unlink()
                parent = fp.parent
                if parent != ANIME_CACHE_DIR and parent.is_dir() and not any(parent.iterdir()):
                    parent.rmdir()
            except OSError:
                pass

    def _update_task(self, task_id: int, **fields: Any) -> None:
        fields["updated_at"] = int(time.time())
        cols = ", ".join(f"{k}=?" for k in fields)
        vals = list(fields.values()) + [task_id]
        with db_session() as conn:
            conn.execute(f"UPDATE anime_cache_tasks SET {cols} WHERE id=?", vals)

    async def _worker_loop(self, worker_idx: int) -> None:
        while True:
            task_id = await self._queue.get()
            try:
                await self._run_task(task_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Cache worker %d error on task %d: %s", worker_idx, task_id, exc)
                self._update_task(task_id, status="failed", error_msg=str(exc)[:300])
            finally:
                self._queue.task_done()

    async def _resolve_stream_for_task(self, task: dict[str, Any]) -> tuple[Any, bool, str]:
        """Return (ResolvedStream, use_clash, used_source_key)."""
        tid = int(task["id"])
        preferred_key = (task.get("source_key") or "").strip()
        hint_url = self._hint_urls.pop(tid, "")

        if hint_url and preferred_key:
            src_row = rules.get_source_row(preferred_key)
            use_clash = bool(src_row["use_clash"]) if src_row else False
            resolved = await sniffer.resolve(hint_url, use_clash=use_clash)
            return resolved, use_clash, preferred_key

        # Auto search enabled sources
        detail = await bangumi.get_subject_detail(int(task["subject_id"]))
        titles = [t for t in [detail.get("title_cn"), detail.get("title"), detail.get("original_title")] if t]
        titles.extend(detail.get("aliases") or [])
        sources = rules.list_sources(only_enabled=True)
        if preferred_key:
            sources.sort(key=lambda s: (0 if s["source_key"] == preferred_key else 1, s["priority"]))

        last_err = "未找到可用播放源"
        for src in sources:
            if tid in self._cancelled_ids:
                raise RuntimeError("任务已取消")
            src_row = rules.get_source_row(src["source_key"])
            if not src_row:
                continue
            try:
                search_res = []
                for kw in titles[:2]:
                    search_res = await rules.search_source(src_row, kw)
                    if search_res:
                        break
                best = rules.pick_best_search_match(titles, search_res)
                if not best:
                    continue
                roads = await rules.fetch_chapters(src_row, best["source"])
                for road in roads:
                    ep = rules.match_episode_in_road(road["episodes"], float(task["ep_sort"]))
                    if not ep:
                        continue
                    try:
                        resolved = await sniffer.resolve(ep["url"], use_clash=bool(src_row["use_clash"]))
                        return resolved, bool(src_row["use_clash"]), src["source_key"]
                    except Exception as e:
                        last_err = f"{src['name']}: {e}"
            except Exception as e:
                last_err = f"{src['name']}: {e}"
        raise RuntimeError(last_err)

    async def _run_task(self, task_id: int) -> None:
        if task_id in self._cancelled_ids:
            return
        with db_session() as conn:
            row = conn.execute("SELECT * FROM anime_cache_tasks WHERE id = ?", (task_id,)).fetchone()
        if not row or row["status"] in ("done", "cancelled"):
            return
        task = dict(row)

        self._update_task(task_id, status="resolving", progress_pct=2, error_msg="")
        resolved, use_clash, used_source_key = await self._resolve_stream_for_task(task)
        if task_id in self._cancelled_ids:
            return

        folder = ANIME_CACHE_DIR / _safe_folder_name(task["subject_title"], int(task["subject_id"]))
        folder.mkdir(parents=True, exist_ok=True)
        final_path = folder / f"{_format_ep_code(float(task['ep_sort']))}.mp4"
        tmp_path = folder / f"{_format_ep_code(float(task['ep_sort']))}.part.mp4"

        self._update_task(task_id, status="downloading", source_key=used_source_key, progress_pct=5)

        tmp_m3u8: Optional[Path] = None
        input_src = resolved.url
        if resolved.playlist_id:
            entry = get_captured_playlist(resolved.playlist_id)
            if not entry:
                raise RuntimeError("捕获的播放列表已过期")
            base_url, text, referer, ua, _ = entry
            # Absolutize URLs in playlist for ffmpeg local file input
            from urllib.parse import urljoin
            lines = []
            for ln in text.splitlines():
                st = ln.strip()
                if not st or st.startswith("#"):
                    if 'URI="' in st:
                        ln = re.sub(r'URI="([^"]+)"', lambda m: f'URI="{urljoin(base_url, m.group(1))}"', ln)
                    lines.append(ln)
                else:
                    lines.append(urljoin(base_url, st))
            fd, tmp_m3u8_str = tempfile.mkstemp(suffix=".m3u8", prefix="animeflow_")
            os.close(fd)
            tmp_m3u8 = Path(tmp_m3u8_str)
            tmp_m3u8.write_text("\n".join(lines) + "\n", encoding="utf-8")
            input_src = str(tmp_m3u8)

        hdrs = f"User-Agent: {resolved.user_agent}\r\n"
        if resolved.referer:
            hdrs += f"Referer: {resolved.referer}\r\n"

        env = os.environ.copy()
        is_loopback = input_src.startswith(("http://127.0.0.1", "http://localhost", "http://[::1]"))
        if use_clash and CLASH_PROXY_URL and not is_loopback:
            env["http_proxy"] = CLASH_PROXY_URL
            env["https_proxy"] = CLASH_PROXY_URL
            env["HTTP_PROXY"] = CLASH_PROXY_URL
            env["HTTPS_PROXY"] = CLASH_PROXY_URL
        else:
            for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
                env.pop(k, None)

        cmd = [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-protocol_whitelist",
            "file,http,https,httpproxy,tcp,tls,crypto,data,pipe",
            "-headers",
            hdrs,
        ]
        if resolved.is_hls:
            cmd.extend(["-allowed_extensions", "ALL"])
        if not tmp_m3u8:
            cmd.extend([
                "-reconnect",
                "1",
                "-reconnect_streamed",
                "1",
                "-reconnect_delay_max",
                "5",
            ])
        cmd.extend([
            "-i",
            input_src,
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            "-progress",
            "pipe:1",
            str(tmp_path),
        ])

        # Use player-supplied real duration if available, else estimate 24 min default for anime
        est_dur_sec = self._hint_durations.pop(task_id, 0.0)
        if est_dur_sec <= 30.0:
            est_dur_sec = 24 * 60.0
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )
            self._running_procs[task_id] = proc
            last_upd = time.time()
            assert proc.stdout is not None
            while True:
                line_b = await proc.stdout.readline()
                if not line_b:
                    break
                line = line_b.decode("utf-8", errors="ignore").strip()
                if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                    try:
                        us = int(line.split("=", 1)[1])
                        sec = us / 1_000_000.0
                        if time.time() - last_upd >= 1.2 and sec > 0:
                            pct = min(98.0, round(5.0 + (sec / est_dur_sec) * 92.0, 1))
                            self._update_task(task_id, progress_pct=pct)
                            last_upd = time.time()
                    except ValueError:
                        pass
            _, stderr_b = await proc.communicate()
            if task_id in self._cancelled_ids:
                if tmp_path.exists():
                    tmp_path.unlink(missing_ok=True)
                return
            if proc.returncode != 0 or not tmp_path.is_file() or tmp_path.stat().st_size < 50_000:
                err_txt = (stderr_b.decode("utf-8", errors="ignore").strip() or f"ffmpeg exit {proc.returncode}")[:300]
                if tmp_path.exists():
                    tmp_path.unlink(missing_ok=True)
                raise RuntimeError(f"下载失败: {err_txt}")

            tmp_path.replace(final_path)
            size = final_path.stat().st_size
            self._update_task(
                task_id,
                status="done",
                progress_pct=100.0,
                file_path=str(final_path),
                file_size=size,
                last_accessed_at=int(time.time()),
                error_msg="",
            )
            logger.info("Cached anime %s %s -> %s (%.1f MB)", task["subject_title"], _format_ep_code(float(task["ep_sort"])), final_path, size / 1048576)
            await asyncio.to_thread(enforce_cache_quota, task_id)
        finally:
            self._running_procs.pop(task_id, None)
            if tmp_m3u8 and tmp_m3u8.exists():
                tmp_m3u8.unlink(missing_ok=True)

    async def check_auto_cache_updates(self) -> int:
        """Scan followed anime with auto_cache=1 and enqueue any newly aired uncached episodes."""
        with db_session() as conn:
            follows = conn.execute(
                """
                SELECT subject_id, MAX(title) AS title, MAX(preferred_source_key) AS source_key,
                       MIN(user_id) AS requested_by
                FROM anime_follows
                WHERE auto_cache = 1
                GROUP BY subject_id
                """
            ).fetchall()
        if not follows:
            return 0
        today = datetime.date.today().isoformat()
        enqueued = 0
        for f in follows:
            sid = int(f["subject_id"])
            try:
                detail = await bangumi.get_subject_detail(sid, force_refresh=True)
                for ep in detail.get("episodes") or []:
                    airdate = (ep.get("airdate") or "").strip()
                    # Only auto-cache episodes that have already aired
                    if airdate and airdate > today:
                        continue
                    ep_sort = float(ep["sort"])
                    existing = get_cached_task_for_episode(sid, ep_sort)
                    if existing and existing["status"] in ("done", "pending", "resolving", "downloading"):
                        continue
                    self.enqueue(
                        subject_id=sid,
                        subject_title=detail.get("title") or f["title"],
                        ep_sort=ep_sort,
                        ep_title=ep.get("name_cn") or ep.get("name") or f"第{ep['ep_label']}集",
                        source_key=f["source_key"] or "",
                        requested_by=int(f["requested_by"] or 1),
                    )
                    enqueued += 1
            except Exception as exc:
                logger.warning("Auto-cache check failed for subject %d: %s", sid, exc)
        if enqueued:
            logger.info("Auto-cache check enqueued %d new episodes", enqueued)
        await asyncio.to_thread(enforce_cache_quota)
        return enqueued


cache_manager = AnimeCacheManager()
