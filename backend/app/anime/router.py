import asyncio
import json
import logging
import re
import time
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel

from ..config import ANIME_CACHE_DIR
from ..db import db_session
from ..media_utils import guess_video_mime, iter_file_range
from ..security import SESSION_COOKIE_NAME, get_user_by_session_token, is_private_unlocked
from . import bangumi, proxy, rules
from .downloader import (
    cache_manager,
    get_cache_disk_stats,
    get_cached_task_for_episode,
    is_auto_cache_on_watch_enabled,
    list_cache_tasks,
    touch_cache_task_access,
)
from .sniffer import sniffer

logger = logging.getLogger("vamos.anime.router")

router = APIRouter(prefix="/api/anime", tags=["anime"])


def get_current_user(request: Request) -> dict[str, Any]:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        auth = request.headers.get("authorization") or ""
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
    if not token:
        token = request.query_params.get("at") or ""
    user = get_user_by_session_token(token)
    if not user:
        raise HTTPException(status_code=401, detail="请先登录")
    return user


def require_admin(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    if not user.get("is_admin"):
        raise HTTPException(status_code=403, detail="仅管理员可执行此操作")
    return user


def _is_priv_unlocked(user: dict[str, Any], x_private_token: Optional[str], pt: Optional[str]) -> bool:
    if not user.get("can_access_private"):
        return False
    return is_private_unlocked(x_private_token or pt)


# ---------- Bangumi Metadata & Image Proxy ----------

@router.get("/calendar")
async def api_anime_calendar(
    refresh: bool = Query(default=False),
    user: dict[str, Any] = Depends(get_current_user),
):
    try:
        days = await bangumi.get_calendar(force_refresh=refresh)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    with db_session() as conn:
        followed_ids = {
            int(r["subject_id"])
            for r in conn.execute("SELECT subject_id FROM anime_follows WHERE user_id = ?", (user["id"],)).fetchall()
        }
    for d in days:
        for it in d["items"]:
            it["followed"] = it["subject_id"] in followed_ids
    return {"days": days}


@router.get("/trending")
async def api_anime_trending(
    sort: str = Query(default="heat"),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=24, ge=1, le=50),
    user: dict[str, Any] = Depends(get_current_user),
):
    try:
        data = await bangumi.get_trending(sort=sort, page=page, limit=limit)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    with db_session() as conn:
        followed_ids = {
            int(r["subject_id"])
            for r in conn.execute("SELECT subject_id FROM anime_follows WHERE user_id = ?", (user["id"],)).fetchall()
        }
    for it in data["items"]:
        it["followed"] = it["subject_id"] in followed_ids
    return data


@router.get("/search")
async def api_anime_search(
    q: str = Query(default=""),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=24, ge=1, le=50),
    user: dict[str, Any] = Depends(get_current_user),
):
    try:
        data = await bangumi.search_subjects(q, page=page, limit=limit)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    with db_session() as conn:
        followed_ids = {
            int(r["subject_id"])
            for r in conn.execute("SELECT subject_id FROM anime_follows WHERE user_id = ?", (user["id"],)).fetchall()
        }
    for it in data["items"]:
        it["followed"] = it["subject_id"] in followed_ids
    return data


@router.get("/image")
async def api_anime_image(url: str = Query(..., min_length=8)):
    try:
        path, mime = await bangumi.fetch_cached_image(url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    return FileResponse(path, media_type=mime, headers={"Cache-Control": "public, max-age=604800"})


@router.get("/subject/{subject_id}")
async def api_anime_subject_detail(
    subject_id: int,
    refresh: bool = Query(default=False),
    user: dict[str, Any] = Depends(get_current_user),
):
    try:
        detail = await bangumi.get_subject_detail(subject_id, force_refresh=refresh)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    with db_session() as conn:
        follow = conn.execute(
            "SELECT * FROM anime_follows WHERE user_id = ? AND subject_id = ?",
            (user["id"], subject_id),
        ).fetchone()
        prog_rows = conn.execute(
            "SELECT * FROM anime_progress WHERE user_id = ? AND subject_id = ?",
            (user["id"], subject_id),
        ).fetchall()
        cache_rows = conn.execute(
            "SELECT * FROM anime_cache_tasks WHERE subject_id = ?",
            (subject_id,),
        ).fetchall()

    prog_by_sort = {float(r["ep_sort"]): dict(r) for r in prog_rows}
    cache_by_sort = {float(r["ep_sort"]): dict(r) for r in cache_rows}

    resume_ep_sort: Optional[float] = None
    latest_ts = 0
    enriched_eps = []
    for ep in detail.get("episodes") or []:
        s = float(ep["sort"])
        pr = prog_by_sort.get(s)
        cr = cache_by_sort.get(s)
        pos = float(pr["position_sec"]) if pr else 0.0
        dur = float(pr["duration_sec"]) if pr else 0.0
        pct = round(min(100.0, (pos / dur) * 100.0), 1) if dur > 0 and pos > 0 else 0.0
        upd = int(pr["updated_at"]) if pr else 0
        if upd > latest_ts:
            latest_ts = upd
            resume_ep_sort = s

        cache_info = None
        if cr:
            fp_ok = cr["status"] == "done" and bool(cr["file_path"]) and Path(cr["file_path"]).is_file()
            cache_info = {
                "task_id": int(cr["id"]),
                "status": cr["status"] if (cr["status"] != "done" or fp_ok) else "missing",
                "progress_pct": float(cr["progress_pct"] or 0),
                "file_size": int(cr["file_size"] or 0),
                "ready": fp_ok,
            }

        enriched_eps.append(
            {
                **ep,
                "progress": {
                    "position_sec": pos,
                    "duration_sec": dur,
                    "percent": pct,
                    "completed": bool(pr["completed"]) if pr else False,
                    "last_source_key": pr["last_source_key"] if pr else "",
                    "last_line_name": pr["last_line_name"] if pr else "",
                    "updated_at": upd,
                },
                "cache": cache_info,
            }
        )

    if resume_ep_sort is None and enriched_eps:
        resume_ep_sort = float(enriched_eps[0]["sort"])

    return {
        **detail,
        "episodes": enriched_eps,
        "resume_ep_sort": resume_ep_sort,
        "follow": {
            "followed": bool(follow),
            "status": follow["status"] if follow else "",
            "auto_cache": bool(follow["auto_cache"]) if follow else False,
            "preferred_source_key": follow["preferred_source_key"] if follow else "",
        },
    }


# ---------- User Follows & Watch Progress ----------

class FollowBody(BaseModel):
    subject_id: int
    title: str
    title_cn: str = ""
    cover_url: str = ""
    total_episodes: int = 0
    air_weekday: int = 0
    status: str = "watching"
    auto_cache: Optional[bool] = None
    preferred_source_key: Optional[str] = None


@router.get("/follows")
def api_anime_follows(user: dict[str, Any] = Depends(get_current_user)):
    with db_session() as conn:
        rows = conn.execute(
            "SELECT * FROM anime_follows WHERE user_id = ? ORDER BY updated_at DESC",
            (user["id"],),
        ).fetchall()
        prog_rows = conn.execute(
            "SELECT * FROM anime_progress WHERE user_id = ? ORDER BY updated_at DESC",
            (user["id"],),
        ).fetchall()
        cache_counts = conn.execute(
            "SELECT subject_id, COUNT(*) AS cnt FROM anime_cache_tasks WHERE status = 'done' GROUP BY subject_id"
        ).fetchall()

    latest_prog: dict[int, dict[str, Any]] = {}
    for pr in prog_rows:
        sid = int(pr["subject_id"])
        if sid not in latest_prog:
            dur = float(pr["duration_sec"] or 0)
            pos = float(pr["position_sec"] or 0)
            latest_prog[sid] = {
                "ep_sort": float(pr["ep_sort"]),
                "ep_title": pr["ep_title"],
                "position_sec": pos,
                "duration_sec": dur,
                "percent": round(min(100.0, (pos / dur) * 100.0), 1) if dur > 0 else 0.0,
                "completed": bool(pr["completed"]),
                "updated_at": int(pr["updated_at"] or 0),
            }
    cached_map = {int(r["subject_id"]): int(r["cnt"]) for r in cache_counts}

    items = []
    for r in rows:
        sid = int(r["subject_id"])
        items.append(
            {
                "subject_id": sid,
                "title": r["title"],
                "title_cn": r["title_cn"],
                "cover_url": r["cover_url"],
                "total_episodes": int(r["total_episodes"] or 0),
                "air_weekday": int(r["air_weekday"] or 0),
                "status": r["status"],
                "auto_cache": bool(r["auto_cache"]),
                "preferred_source_key": r["preferred_source_key"],
                "cached_count": cached_map.get(sid, 0),
                "progress": latest_prog.get(sid),
                "updated_at": int(r["updated_at"] or 0),
            }
        )
    return {"items": items}


@router.post("/follows")
def api_anime_follow_upsert(body: FollowBody, user: dict[str, Any] = Depends(get_current_user)):
    now = int(time.time())
    with db_session() as conn:
        existing = conn.execute(
            "SELECT * FROM anime_follows WHERE user_id = ? AND subject_id = ?",
            (user["id"], body.subject_id),
        ).fetchone()
        auto_cache = (
            int(body.auto_cache)
            if body.auto_cache is not None
            else (int(existing["auto_cache"]) if existing else 0)
        )
        pref_src = (
            body.preferred_source_key
            if body.preferred_source_key is not None
            else (existing["preferred_source_key"] if existing else "")
        )
        conn.execute(
            """
            INSERT INTO anime_follows(
                user_id, subject_id, title, title_cn, cover_url, total_episodes,
                air_weekday, status, auto_cache, preferred_source_key, updated_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, subject_id) DO UPDATE SET
                title = CASE WHEN excluded.title != '' THEN excluded.title ELSE anime_follows.title END,
                title_cn = CASE WHEN excluded.title_cn != '' THEN excluded.title_cn ELSE anime_follows.title_cn END,
                cover_url = CASE WHEN excluded.cover_url != '' THEN excluded.cover_url ELSE anime_follows.cover_url END,
                total_episodes = CASE WHEN excluded.total_episodes > 0 THEN excluded.total_episodes ELSE anime_follows.total_episodes END,
                status = excluded.status,
                auto_cache = excluded.auto_cache,
                preferred_source_key = excluded.preferred_source_key,
                updated_at = excluded.updated_at
            """,
            (
                user["id"],
                body.subject_id,
                body.title,
                body.title_cn,
                body.cover_url,
                body.total_episodes,
                body.air_weekday,
                body.status,
                auto_cache,
                pref_src,
                now,
            ),
        )
    return {"ok": True, "auto_cache": bool(auto_cache)}


@router.delete("/follows/{subject_id}")
def api_anime_unfollow(subject_id: int, user: dict[str, Any] = Depends(get_current_user)):
    with db_session() as conn:
        conn.execute(
            "DELETE FROM anime_follows WHERE user_id = ? AND subject_id = ?",
            (user["id"], subject_id),
        )
    return {"ok": True}


class AnimeProgressBody(BaseModel):
    subject_id: int
    ep_sort: float
    ep_id: int = 0
    ep_title: str = ""
    subject_title: str = ""
    cover_url: str = ""
    position_sec: float = 0.0
    duration_sec: float = 0.0
    last_source_key: str = ""
    last_line_name: str = ""


@router.post("/progress")
def api_anime_save_progress(body: AnimeProgressBody, user: dict[str, Any] = Depends(get_current_user)):
    pos = max(0.0, float(body.position_sec))
    dur = max(0.0, float(body.duration_sec))
    completed = 1 if (dur > 60 and (pos / dur >= 0.93 or (dur - pos) <= 45)) else 0
    now = int(time.time())
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO anime_progress(
                user_id, subject_id, ep_sort, ep_id, ep_title, subject_title, cover_url,
                position_sec, duration_sec, completed, last_source_key, last_line_name, updated_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, subject_id, ep_sort) DO UPDATE SET
                ep_id = CASE WHEN excluded.ep_id > 0 THEN excluded.ep_id ELSE anime_progress.ep_id END,
                ep_title = CASE WHEN excluded.ep_title != '' THEN excluded.ep_title ELSE anime_progress.ep_title END,
                subject_title = CASE WHEN excluded.subject_title != '' THEN excluded.subject_title ELSE anime_progress.subject_title END,
                cover_url = CASE WHEN excluded.cover_url != '' THEN excluded.cover_url ELSE anime_progress.cover_url END,
                position_sec = excluded.position_sec,
                duration_sec = CASE WHEN excluded.duration_sec > 0 THEN excluded.duration_sec ELSE anime_progress.duration_sec END,
                completed = excluded.completed,
                last_source_key = CASE WHEN excluded.last_source_key != '' THEN excluded.last_source_key ELSE anime_progress.last_source_key END,
                last_line_name = CASE WHEN excluded.last_line_name != '' THEN excluded.last_line_name ELSE anime_progress.last_line_name END,
                updated_at = excluded.updated_at
            """,
            (
                user["id"],
                body.subject_id,
                float(body.ep_sort),
                body.ep_id,
                body.ep_title,
                body.subject_title,
                body.cover_url,
                pos,
                dur,
                completed,
                body.last_source_key,
                body.last_line_name,
                now,
            ),
        )
    return {"ok": True, "completed": bool(completed)}


def _private_source_keys(conn) -> set[str]:
    rows = conn.execute("SELECT source_key FROM anime_sources WHERE is_private = 1").fetchall()
    return {str(r["source_key"]) for r in rows if r["source_key"]}


@router.get("/continue")
def api_anime_continue(
    limit: int = Query(default=12, ge=1, le=50),
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    priv_unlocked = _is_priv_unlocked(user, x_private_token, pt)
    with db_session() as conn:
        priv_keys = _private_source_keys(conn)
        rows = conn.execute(
            """
            SELECT * FROM anime_progress
            WHERE user_id = ? AND position_sec >= 5
            ORDER BY updated_at DESC
            LIMIT 120
            """,
            (user["id"],),
        ).fetchall()
    priv_subjects: set[int] = set()
    if priv_keys:
        for r in rows:
            if (r["last_source_key"] or "") in priv_keys:
                priv_subjects.add(int(r["subject_id"]))

    seen: set[int] = set()
    items = []
    for r in rows:
        sid = int(r["subject_id"])
        if sid in seen:
            continue
        is_priv = sid in priv_subjects
        if is_priv and not priv_unlocked:
            continue
        seen.add(sid)
        dur = float(r["duration_sec"] or 0)
        pos = float(r["position_sec"] or 0)
        pct = round(min(100.0, (pos / dur) * 100.0), 1) if dur > 0 else 0.0
        items.append(
            {
                "subject_id": sid,
                "subject_title": r["subject_title"],
                "cover_url": r["cover_url"],
                "ep_sort": float(r["ep_sort"]),
                "ep_title": r["ep_title"],
                "position_sec": pos,
                "duration_sec": dur,
                "percent": pct,
                "completed": bool(r["completed"]),
                "last_source_key": r["last_source_key"],
                "is_private": is_priv,
                "updated_at": int(r["updated_at"] or 0),
            }
        )
        if len(items) >= limit:
            break
    return {"items": items}


@router.get("/history")
def api_anime_history(
    limit: int = Query(default=100, ge=1, le=300),
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    """Per-user aggregated anime watch history (online Bangumi + local anime library)."""
    priv_unlocked = _is_priv_unlocked(user, x_private_token, pt)
    uid = int(user["id"])

    with db_session() as conn:
        priv_keys = _private_source_keys(conn)
        online_rows = conn.execute(
            """
            SELECT * FROM anime_progress
            WHERE user_id = ? AND (position_sec >= 2 OR completed = 1)
            ORDER BY updated_at DESC
            """,
            (uid,),
        ).fetchall()
        follow_ids = {
            int(r["subject_id"])
            for r in conn.execute("SELECT subject_id FROM anime_follows WHERE user_id = ?", (uid,)).fetchall()
        }
        cache_counts = {
            int(r["subject_id"]): int(r["cnt"])
            for r in conn.execute(
                "SELECT subject_id, COUNT(*) AS cnt FROM anime_cache_tasks WHERE status = 'done' GROUP BY subject_id"
            ).fetchall()
        }
        local_rows = conn.execute(
            """
            SELECT p.*, f.episode_title, f.season_num, f.episode_num, f.duration AS f_duration,
                   f.thumb_path,
                   i.id AS item_id, i.title AS item_title, i.is_private,
                   i.cover_path, i.file_count, i.updated_at AS item_updated_at
            FROM play_progress p
            JOIN media_files f ON f.id = p.file_id
            JOIN media_items i ON i.id = p.item_id
            WHERE p.user_id = ? AND i.library_key = 'anime'
              AND (p.position_sec >= 2 OR p.completed = 1)
              AND (? = 1 OR i.is_private = 0)
            ORDER BY p.updated_at DESC
            """,
            (uid, int(priv_unlocked)),
        ).fetchall()

    # Aggregate online anime by subject_id (latest watched episode wins)
    online_latest: dict[int, Any] = {}
    online_ep_counts: dict[int, int] = {}
    online_priv_sids: set[int] = set()
    for r in online_rows:
        sid = int(r["subject_id"])
        online_ep_counts[sid] = online_ep_counts.get(sid, 0) + 1
        if (r["last_source_key"] or "") in priv_keys:
            online_priv_sids.add(sid)
        if sid not in online_latest:
            online_latest[sid] = r

    items: list[dict[str, Any]] = []
    for sid, r in online_latest.items():
        is_priv = sid in online_priv_sids
        if is_priv and not priv_unlocked:
            continue
        dur = float(r["duration_sec"] or 0)
        pos = float(r["position_sec"] or 0)
        comp = bool(r["completed"])
        pct = 100.0 if comp else (round(min(100.0, (pos / dur) * 100.0), 1) if dur > 0 else 0.0)
        items.append(
            {
                "kind": "online",
                "subject_id": sid,
                "item_id": 0,
                "file_id": 0,
                "title": r["subject_title"] or f"Bangumi #{sid}",
                "cover_url": r["cover_url"] or "",
                "ep_sort": float(r["ep_sort"]),
                "ep_title": r["ep_title"] or "",
                "position_sec": pos,
                "duration_sec": dur,
                "percent": pct,
                "completed": comp,
                "watched_episodes": online_ep_counts.get(sid, 1),
                "last_source_key": r["last_source_key"] or "",
                "last_line_name": r["last_line_name"] or "",
                "followed": sid in follow_ids,
                "cached_count": cache_counts.get(sid, 0),
                "is_private": is_priv,
                "updated_at": int(r["updated_at"] or 0),
            }
        )

    # Aggregate local anime by item_id
    local_latest: dict[int, Any] = {}
    local_ep_counts: dict[int, int] = {}
    for r in local_rows:
        iid = int(r["item_id"])
        local_ep_counts[iid] = local_ep_counts.get(iid, 0) + 1
        if iid not in local_latest:
            local_latest[iid] = r

    for iid, r in local_latest.items():
        dur = float(r["f_duration"] or r["duration_sec"] or 0)
        pos = float(r["position_sec"] or 0)
        comp = bool(r["completed"])
        pct = 100.0 if comp else (round(min(100.0, (pos / dur) * 100.0), 1) if dur > 0 else 0.0)
        cover_url = (
            f"/api/image/item/{iid}?type=cover&v={r['item_updated_at']}"
            if r["cover_path"]
            else (f"/api/image/thumb/{r['file_id']}" if r["thumb_path"] else "")
        )
        items.append(
            {
                "kind": "local",
                "subject_id": 0,
                "item_id": iid,
                "file_id": int(r["file_id"]),
                "title": r["item_title"],
                "cover_url": cover_url,
                "ep_sort": float(r["episode_num"] or 1),
                "ep_title": r["episode_title"] or "",
                "file_count": int(r["file_count"] or 1),
                "position_sec": pos,
                "duration_sec": dur,
                "percent": pct,
                "completed": comp,
                "watched_episodes": local_ep_counts.get(iid, 1),
                "last_source_key": "",
                "last_line_name": "",
                "followed": False,
                "cached_count": 0,
                "is_private": bool(r["is_private"]),
                "updated_at": int(r["updated_at"] or 0),
            }
        )

    items.sort(key=lambda x: x["updated_at"], reverse=True)
    items = items[:limit]
    return {
        "items": items,
        "total": len(items),
        "user": {
            "id": uid,
            "username": user.get("username") or "",
            "display_name": user.get("display_name") or user.get("username") or "",
        },
    }


@router.delete("/history/online/{subject_id}")
def api_anime_history_delete_online(subject_id: int, user: dict[str, Any] = Depends(get_current_user)):
    with db_session() as conn:
        conn.execute(
            "DELETE FROM anime_progress WHERE user_id = ? AND subject_id = ?",
            (user["id"], subject_id),
        )
    return {"ok": True}


@router.delete("/history/local/{item_id}")
def api_anime_history_delete_local(item_id: int, user: dict[str, Any] = Depends(get_current_user)):
    with db_session() as conn:
        conn.execute(
            "DELETE FROM play_progress WHERE user_id = ? AND item_id = ?",
            (user["id"], item_id),
        )
    return {"ok": True}


@router.delete("/history")
def api_anime_history_clear(
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    priv_unlocked = _is_priv_unlocked(user, x_private_token, pt)
    uid = int(user["id"])
    with db_session() as conn:
        if priv_unlocked:
            cur1 = conn.execute("DELETE FROM anime_progress WHERE user_id = ?", (uid,))
            cur2 = conn.execute(
                """
                DELETE FROM play_progress
                WHERE user_id = ? AND item_id IN (SELECT id FROM media_items WHERE library_key = 'anime')
                """,
                (uid,),
            )
        else:
            priv_keys = _private_source_keys(conn)
            if priv_keys:
                placeholders = ",".join("?" for _ in priv_keys)
                cur1 = conn.execute(
                    f"""
                    DELETE FROM anime_progress
                    WHERE user_id = ? AND subject_id NOT IN (
                        SELECT DISTINCT subject_id FROM anime_progress
                        WHERE user_id = ? AND last_source_key IN ({placeholders})
                    )
                    """,
                    (uid, uid, *priv_keys),
                )
            else:
                cur1 = conn.execute("DELETE FROM anime_progress WHERE user_id = ?", (uid,))
            cur2 = conn.execute(
                """
                DELETE FROM play_progress
                WHERE user_id = ? AND item_id IN (
                    SELECT id FROM media_items WHERE library_key = 'anime' AND is_private = 0
                )
                """,
                (uid,),
            )
        deleted = (cur1.rowcount or 0) + (cur2.rowcount or 0)
    return {"ok": True, "deleted": deleted}


# ---------- AnimeFlow Source Rules Management ----------

class UpdateSourceBody(BaseModel):
    enabled: Optional[bool] = None
    priority: Optional[int] = None
    use_clash: Optional[bool] = None
    force_proxy: Optional[bool] = None
    is_private: Optional[bool] = None


class ImportSourceBody(BaseModel):
    source_key: str = ""
    rule_json: str
    use_clash: Optional[bool] = None
    force_proxy: Optional[bool] = None
    is_private: Optional[bool] = None


@router.get("/sources")
def api_list_sources(
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    include_priv = bool(user.get("is_admin")) or _is_priv_unlocked(user, x_private_token, pt)
    return {"sources": rules.list_sources(only_enabled=False, include_private=include_priv)}


@router.post("/sources/sync")
async def api_sync_sources(user: dict[str, Any] = Depends(require_admin)):
    try:
        res = await rules.sync_official_rules()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    return {"ok": True, **res, "sources": rules.list_sources(only_enabled=False, include_private=True)}


@router.post("/sources/import")
def api_import_source(body: ImportSourceBody, user: dict[str, Any] = Depends(require_admin)):
    try:
        rule_obj = json.loads(body.rule_json)
        if not isinstance(rule_obj, dict):
            raise ValueError("规则 JSON 必须是一个对象")
        skey = body.source_key.strip() or re.sub(r"[^a-zA-Z0-9_-]", "", (rule_obj.get("name") or "custom")) or f"custom_{int(time.time())}"
        item = rules.upsert_source_rule(
            skey,
            rule_obj,
            force_enabled=True,
            use_clash=body.use_clash,
            force_proxy=body.force_proxy,
            is_private=body.is_private,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"导入规则失败: {exc}")
    return {"ok": True, "source": item}


@router.put("/sources/{source_key}")
def api_update_source(
    source_key: str,
    body: UpdateSourceBody,
    user: dict[str, Any] = Depends(require_admin),
):
    row = rules.get_source_row(source_key)
    if not row:
        raise HTTPException(status_code=404, detail="数据源不存在")
    en = int(body.enabled) if body.enabled is not None else int(row["enabled"])
    prio = int(body.priority) if body.priority is not None else int(row["priority"])
    clash = int(body.use_clash) if body.use_clash is not None else int(row["use_clash"])
    fproxy = int(body.force_proxy) if body.force_proxy is not None else int(row["force_proxy"])
    priv = int(body.is_private) if body.is_private is not None else int(row["is_private"])
    with db_session() as conn:
        conn.execute(
            "UPDATE anime_sources SET enabled=?, priority=?, use_clash=?, force_proxy=?, is_private=?, updated_at=? WHERE source_key=?",
            (en, prio, clash, fproxy, priv, int(time.time()), source_key),
        )
        updated = conn.execute("SELECT * FROM anime_sources WHERE source_key = ?", (source_key,)).fetchone()
    return {"ok": True, "source": rules.serialize_source(updated)}


@router.delete("/sources/{source_key}")
def api_delete_source(source_key: str, user: dict[str, Any] = Depends(require_admin)):
    with db_session() as conn:
        conn.execute("DELETE FROM anime_sources WHERE source_key = ?", (source_key,))
    return {"ok": True}


# ---------- Source Search, Matching & Stream Resolution ----------

@router.get("/source-search")
async def api_source_direct_search(
    q: str = Query(..., min_length=1),
    source_key: str = Query(default=""),
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    unlocked = _is_priv_unlocked(user, x_private_token, pt)
    enabled = rules.list_sources(only_enabled=True, include_private=unlocked)
    if source_key:
        enabled = [s for s in enabled if s["source_key"] == source_key]

    async def _query_one(src: dict[str, Any]) -> dict[str, Any]:
        row = rules.get_source_row(src["source_key"])
        try:
            res = await asyncio.wait_for(rules.search_source(row, q), timeout=25.0)
            return {"source_key": src["source_key"], "source_name": src["name"], "is_private": src["is_private"], "items": res, "error": ""}
        except Exception as exc:
            return {"source_key": src["source_key"], "source_name": src["name"], "is_private": src["is_private"], "items": [], "error": str(exc)[:120]}

    results = await asyncio.gather(*[_query_one(s) for s in enabled])
    return {"results": results}


@router.get("/source-chapters")
async def api_source_chapters(
    source_key: str = Query(...),
    source_val: str = Query(...),
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    row = rules.get_source_row(source_key)
    if not row:
        raise HTTPException(status_code=404, detail="数据源不存在")
    if row["is_private"] and not _is_priv_unlocked(user, x_private_token, pt):
        raise HTTPException(status_code=403, detail="私密片库未解锁")
    try:
        roads = await asyncio.wait_for(rules.fetch_chapters(row, source_val), timeout=20.0)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"获取剧集列表失败: {exc}")
    return {"source_key": source_key, "source_name": row["name"], "roads": roads}


_PROBE_CACHE: dict[tuple[int, str, bool], tuple[float, list[dict[str, Any]]]] = {}
_PROBE_CACHE_TTL_SEC = 300.0


def _probe_cache_get(key: tuple[int, str, bool]) -> Optional[list[dict[str, Any]]]:
    entry = _PROBE_CACHE.get(key)
    if not entry:
        return None
    ts, data = entry
    if time.time() - ts > _PROBE_CACHE_TTL_SEC:
        _PROBE_CACHE.pop(key, None)
        return None
    return data


def _probe_cache_set(key: tuple[int, str, bool], data: list[dict[str, Any]]) -> None:
    if len(_PROBE_CACHE) > 120:
        # Evict oldest quarter
        oldest = sorted(_PROBE_CACHE.items(), key=lambda kv: kv[1][0])[:30]
        for k, _ in oldest:
            _PROBE_CACHE.pop(k, None)
    _PROBE_CACHE[key] = (time.time(), data)


def _extract_short_title(title: str) -> str:
    """Strip subtitle after ～ / ~ / : / ： / （ / ( for cleaner source search (e.g. 黑兽～xxx～ -> 黑兽)."""
    t = (title or "").strip()
    if not t:
        return ""
    m = re.split(r"[～~：:\-—–（(\[【]", t, maxsplit=1)
    head = m[0].strip() if m else ""
    if len(head) >= 2 and head != t:
        return head
    return ""


async def _prepare_probe_context(
    subject_id: int,
    keyword: str,
    user: dict[str, Any],
    x_private_token: Optional[str],
    pt: Optional[str],
    include_private: bool,
) -> tuple[list[str], str, list[dict[str, Any]], bool]:
    try:
        detail = await bangumi.get_subject_detail(subject_id)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    titles = [t for t in [keyword.strip(), detail.get("title_cn"), detail.get("title"), detail.get("original_title")] if t]
    titles.extend(detail.get("aliases") or [])
    # Add short main-title variant (before ～/:/() etc.) so matching and fallback hit cleanly
    for base in list(titles[:3]):
        short = _extract_short_title(base)
        if short and short not in titles:
            titles.append(short)
    titles = list(dict.fromkeys(titles))
    primary_kw = titles[0] if titles else ""

    priv_allowed = bool(include_private) and _is_priv_unlocked(user, x_private_token, pt)
    enabled = rules.list_sources(only_enabled=True, include_private=priv_allowed)
    if not enabled:
        try:
            await rules.sync_official_rules()
            enabled = rules.list_sources(only_enabled=True, include_private=priv_allowed)
        except Exception as exc:
            logger.warning("Auto-sync on empty sources failed: %s", exc)
    return titles, primary_kw, enabled, priv_allowed


async def _probe_single_source(
    src: dict[str, Any],
    titles: list[str],
    primary_kw: str,
    *,
    user_custom_kw: bool = False,
) -> dict[str, Any]:
    row = rules.get_source_row(src["source_key"])
    is_priv = bool(src.get("is_private"))
    prio = int(src.get("priority") or 100)
    # Private Playwright sources (like hanime-bridge) do multi-step search; prefer short main title to avoid 20s+ misses
    effective_kw = primary_kw
    if is_priv:
        short_kw = _extract_short_title(primary_kw)
        if short_kw:
            effective_kw = short_kw
    search_timeout = 35.0 if is_priv else 8.0
    fallback_timeout = 6.0
    chapter_timeout = 20.0 if is_priv else 8.0
    try:
        t0 = time.monotonic()
        search_items = await asyncio.wait_for(rules.search_source(row, effective_kw), timeout=search_timeout)
        elapsed = time.monotonic() - t0
        # Only try secondary title if the source responded quickly and returned 0 results
        if not search_items and not is_priv and elapsed < 4.5:
            fallback_kw = _extract_short_title(primary_kw) or (titles[1] if len(titles) > 1 else "")
            if fallback_kw and fallback_kw != effective_kw:
                search_items = await asyncio.wait_for(rules.search_source(row, fallback_kw), timeout=fallback_timeout)
        best = rules.pick_best_search_match(titles, search_items)
        if not best:
            return {
                "source_key": src["source_key"],
                "source_name": src["name"],
                "priority": prio,
                "is_private": is_priv,
                "matched": False,
                "candidates": search_items[:8],
                "roads": [],
                "error": "",
            }
        roads = await asyncio.wait_for(rules.fetch_chapters(row, best["source"]), timeout=chapter_timeout)
        return {
            "source_key": src["source_key"],
            "source_name": src["name"],
            "priority": prio,
            "is_private": is_priv,
            "matched": bool(roads),
            "matched_title": best["name"],
            "matched_source": best["source"],
            "match_score": best["score"],
            "candidates": search_items[:8],
            "roads": roads,
            "error": "",
        }
    except Exception as exc:
        err_msg = str(exc) or type(exc).__name__
        return {
            "source_key": src["source_key"],
            "source_name": src["name"],
            "priority": prio,
            "is_private": is_priv,
            "matched": False,
            "candidates": [],
            "roads": [],
            "error": err_msg[:120],
        }


@router.get("/subject/{subject_id}/sources")
async def api_subject_match_sources(
    subject_id: int,
    keyword: str = Query(default=""),
    include_private: bool = Query(default=False),
    refresh: bool = Query(default=False),
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    titles, primary_kw, enabled, priv_allowed = await _prepare_probe_context(
        subject_id, keyword, user, x_private_token, pt, include_private
    )
    cache_key = (subject_id, primary_kw, priv_allowed)
    if not refresh:
        cached = _probe_cache_get(cache_key)
        if cached is not None:
            return {"subject_id": subject_id, "keyword": primary_kw, "sources": cached}

    probed = await asyncio.gather(*[_probe_single_source(s, titles, primary_kw) for s in enabled])
    _probe_cache_set(cache_key, probed)
    return {"subject_id": subject_id, "keyword": primary_kw, "sources": probed}


@router.get("/subject/{subject_id}/sources/stream")
async def api_subject_match_sources_stream(
    subject_id: int,
    keyword: str = Query(default=""),
    include_private: bool = Query(default=False),
    refresh: bool = Query(default=False),
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    titles, primary_kw, enabled, priv_allowed = await _prepare_probe_context(
        subject_id, keyword, user, x_private_token, pt, include_private
    )
    cache_key = (subject_id, primary_kw, priv_allowed)
    cached = None if refresh else _probe_cache_get(cache_key)

    async def _gen():
        if cached is not None:
            yield json.dumps({"type": "meta", "total": len(cached), "keyword": primary_kw, "cached": True}, ensure_ascii=False) + "\n"
            for item in cached:
                yield json.dumps({"type": "source", "source": item}, ensure_ascii=False) + "\n"
            yield json.dumps({"type": "done"}, ensure_ascii=False) + "\n"
            return

        yield json.dumps({"type": "meta", "total": len(enabled), "keyword": primary_kw, "cached": False}, ensure_ascii=False) + "\n"
        order_map = {s["source_key"]: idx for idx, s in enumerate(enabled)}
        tasks = [asyncio.create_task(_probe_single_source(s, titles, primary_kw)) for s in enabled]
        collected: list[dict[str, Any]] = []
        try:
            for coro in asyncio.as_completed(tasks):
                item = await coro
                collected.append(item)
                yield json.dumps({"type": "source", "source": item}, ensure_ascii=False) + "\n"
            collected.sort(key=lambda x: order_map.get(x["source_key"], 999))
            _probe_cache_set(cache_key, collected)
            yield json.dumps({"type": "done"}, ensure_ascii=False) + "\n"
        finally:
            for t in tasks:
                if not t.done():
                    t.cancel()

    return StreamingResponse(
        _gen(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


class ResolveEpisodeBody(BaseModel):
    subject_id: Optional[int] = None
    ep_sort: Optional[float] = None
    source_key: str = ""
    episode_url: str = ""
    force_online: bool = False
    bypass_cache: bool = False


@router.post("/resolve")
async def api_anime_resolve(
    body: ResolveEpisodeBody,
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    if not body.force_online and body.subject_id is not None and body.ep_sort is not None:
        cached = get_cached_task_for_episode(body.subject_id, body.ep_sort)
        if cached and cached["status"] == "done":
            touch_cache_task_access(int(cached["id"]))
            return {
                "mode": "local_cache",
                "is_hls": False,
                "direct_url": f"/api/anime/cache/stream/{cached['id']}",
                "proxy_url": f"/api/anime/cache/stream/{cached['id']}",
                "prefer_proxy": False,
                "task_id": int(cached["id"]),
                "source_key": cached.get("source_key") or "",
            }

    if not body.episode_url:
        raise HTTPException(status_code=400, detail="缺少剧集播放地址，请先选择播放源和线路")

    src_row = rules.get_source_row(body.source_key) if body.source_key else None
    if src_row and src_row["is_private"] and not _is_priv_unlocked(user, x_private_token, pt):
        raise HTTPException(status_code=403, detail="私密片库未解锁")
    use_clash = bool(src_row["use_clash"]) if src_row else False
    force_proxy = bool(src_row["force_proxy"]) if src_row else False

    try:
        resolved = await sniffer.resolve(
            body.episode_url,
            use_clash=use_clash,
            bypass_cache=body.bypass_cache,
        )
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"解析播放源失败: {exc}")

    payload = proxy.build_playback_payload(resolved, use_clash=use_clash, force_proxy=force_proxy)
    return {
        **payload,
        "source_key": body.source_key,
        "sniffed": resolved.sniffed,
    }


# ---------- Signed Media Proxy (No cookie needed, protected by HMAC tk) ----------

@router.get("/proxy/playlist/{pid}.m3u8")
def api_anime_proxy_playlist(pid: str, tk: str = Query(...)):
    return proxy.serve_captured_playlist(pid, tk)


@router.api_route("/proxy/stream", methods=["GET", "HEAD"])
async def api_anime_proxy_stream(request: Request, tk: str = Query(...)):
    return await proxy.proxy_media_stream(tk, request)


# ---------- Server-Side Cache Download & Local Streaming ----------

class EnqueueCacheItem(BaseModel):
    ep_sort: float
    ep_title: str = ""
    episode_url: str = ""
    duration_sec: float = 0.0


class EnqueueCacheBody(BaseModel):
    subject_id: int
    subject_title: str
    source_key: str = ""
    episodes: list[EnqueueCacheItem]


@router.get("/cache/episode")
def api_anime_cache_episode_status(
    subject_id: int = Query(...),
    ep_sort: float = Query(...),
    user: dict[str, Any] = Depends(get_current_user),
):
    auto_on = is_auto_cache_on_watch_enabled()
    task = get_cached_task_for_episode(subject_id, ep_sort)
    if not task:
        return {
            "cached": False,
            "status": "none",
            "progress_pct": 0.0,
            "file_size": 0,
            "task_id": 0,
            "stream_url": "",
            "source_key": "",
            "auto_cache_on_watch": auto_on,
        }
    is_done = task["status"] == "done" and bool(task.get("file_path")) and Path(task["file_path"]).is_file()
    return {
        "cached": is_done,
        "status": "done" if is_done else task["status"],
        "progress_pct": 100.0 if is_done else float(task.get("progress_pct") or 0.0),
        "file_size": int(task.get("file_size") or 0),
        "task_id": int(task["id"]),
        "stream_url": f"/api/anime/cache/stream/{task['id']}" if is_done else "",
        "source_key": task.get("source_key") or "",
        "auto_cache_on_watch": auto_on,
    }


@router.get("/cache/tasks")
def api_anime_cache_tasks(
    subject_id: Optional[int] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    return {
        "tasks": list_cache_tasks(subject_id=subject_id),
        "stats": get_cache_disk_stats(),
    }


@router.post("/cache/enqueue")
def api_anime_cache_enqueue(
    body: EnqueueCacheBody,
    user: dict[str, Any] = Depends(get_current_user),
):
    if not body.episodes:
        raise HTTPException(status_code=400, detail="请选择至少一集进行缓存")
    tasks = []
    for ep in body.episodes[:100]:
        t = cache_manager.enqueue(
            subject_id=body.subject_id,
            subject_title=body.subject_title,
            ep_sort=ep.ep_sort,
            ep_title=ep.ep_title,
            source_key=body.source_key,
            requested_by=user["id"],
            episode_url=ep.episode_url,
            duration_sec=ep.duration_sec,
        )
        tasks.append(t)
    return {"ok": True, "count": len(tasks), "tasks": tasks}


@router.post("/cache/tasks/{task_id}/cancel")
def api_anime_cache_cancel(task_id: int, user: dict[str, Any] = Depends(get_current_user)):
    cache_manager.cancel_task(task_id)
    return {"ok": True}


@router.post("/cache/tasks/{task_id}/retry")
def api_anime_cache_retry(task_id: int, user: dict[str, Any] = Depends(get_current_user)):
    with db_session() as conn:
        row = conn.execute("SELECT * FROM anime_cache_tasks WHERE id = ?", (task_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="缓存任务不存在")
    t = cache_manager.enqueue(
        subject_id=int(row["subject_id"]),
        subject_title=row["subject_title"],
        ep_sort=float(row["ep_sort"]),
        ep_title=row["ep_title"],
        source_key=row["source_key"],
        requested_by=user["id"],
    )
    return {"ok": True, "task": t}


@router.delete("/cache/tasks/{task_id}")
def api_anime_cache_delete(task_id: int, user: dict[str, Any] = Depends(get_current_user)):
    cache_manager.delete_task(task_id)
    return {"ok": True}


@router.api_route("/cache/stream/{task_id}", methods=["GET", "HEAD"])
async def api_anime_cache_stream(
    task_id: int,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
):
    with db_session() as conn:
        row = conn.execute("SELECT * FROM anime_cache_tasks WHERE id = ?", (task_id,)).fetchone()
    if not row or row["status"] != "done" or not row["file_path"]:
        raise HTTPException(status_code=404, detail="缓存文件不存在")
    video_path = Path(row["file_path"]).resolve()
    if not video_path.is_file() or not str(video_path).startswith(str(ANIME_CACHE_DIR.resolve())):
        raise HTTPException(status_code=404, detail="磁盘上找不到该缓存文件")
    touch_cache_task_access(task_id)

    file_size = (await asyncio.to_thread(video_path.stat)).st_size
    mime = guess_video_mime(video_path)
    range_header = request.headers.get("range")

    start = 0
    end = file_size - 1
    status_code = 200
    headers: dict[str, str] = {"Accept-Ranges": "bytes"}

    if range_header:
        m = re.match(r"bytes=(\d*)-(\d*)", range_header.strip())
        if not m:
            raise HTTPException(status_code=416, detail="Invalid Range")
        start_s, end_s = m.group(1), m.group(2)
        if start_s == "" and end_s != "":
            suffix = int(end_s)
            start = max(0, file_size - suffix)
            end = file_size - 1
        else:
            start = int(start_s) if start_s else 0
            end = int(end_s) if end_s else file_size - 1
        if start >= file_size or end < start:
            raise HTTPException(status_code=416, headers={"Content-Range": f"bytes */{file_size}"})
        end = min(end, file_size - 1)
        status_code = 206
        headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"

    headers["Content-Length"] = str(max(0, end - start + 1))
    if request.method == "HEAD":
        return Response(status_code=status_code, media_type=mime, headers=headers)

    return StreamingResponse(
        iter_file_range(video_path, start, end, request=request),
        status_code=status_code,
        media_type=mime,
        headers=headers,
    )
