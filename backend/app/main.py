import asyncio
import hashlib
import json
import logging
import mimetypes
import random
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .anime import bangumi as anime_bangumi
from .anime import proxy as anime_proxy
from .anime.downloader import cache_manager
from .anime.router import get_current_user, require_admin, router as anime_router
from .anime.sniffer import sniffer
from .comics import get_comic_scan_status, read_comic_page, scan_comics_library, trigger_comic_scan_async
from .config import (
    ANIME_AUTO_CACHE_INTERVAL_SEC,
    ANIME_CACHE_DIR,
    ANIME_CACHE_MAX_GB,
    CLASH_PROXY_URL,
    COMIC_AUTO_SCAN_INTERVAL_SEC,
    COMIC_ROOTS,
    COVERS_DIR,
    LIB_BY_KEY,
    MEDIA_ROOT,
    WEB_DIR,
)
from .db import db_session, get_setting, init_db, set_setting
from .media_utils import (
    build_web_stream_cmd,
    check_nvenc_available,
    check_vaapi_available,
    convert_external_subtitle_to_vtt,
    extract_internal_subtitle_to_vtt,
    get_hw_accel_mode,
    guess_video_mime,
    iter_file_range,
    shift_vtt_timestamps,
)
from .scanner import (
    get_all_library_meta,
    get_scan_status,
    list_custom_libraries,
    resolve_media_path,
    trigger_scan_async,
)
from .security import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    authenticate_user,
    change_own_password,
    change_pin,
    create_session,
    create_user,
    delete_session,
    delete_user,
    ensure_security_settings,
    is_private_unlocked,
    issue_private_token,
    list_users,
    update_user,
    verify_pin,
)
from .tmdb import download_tmdb_image, search_tmdb

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("vamos.cinema")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    ensure_security_settings()
    check_nvenc_available()
    check_vaapi_available()
    trigger_scan_async(generate_thumbs=True)
    trigger_comic_scan_async()
    cache_manager.start()

    stop_evt = asyncio.Event()

    async def _hourly_comic_scan_loop():
        interval = max(300, COMIC_AUTO_SCAN_INTERVAL_SEC)
        while not stop_evt.is_set():
            try:
                await asyncio.wait_for(stop_evt.wait(), timeout=interval)
                break
            except asyncio.TimeoutError:
                logger.info("Scheduled hourly comic scan triggered")
                trigger_comic_scan_async()

    async def _anime_auto_cache_loop():
        interval = max(600, ANIME_AUTO_CACHE_INTERVAL_SEC)
        while not stop_evt.is_set():
            try:
                await asyncio.wait_for(stop_evt.wait(), timeout=interval)
                break
            except asyncio.TimeoutError:
                try:
                    await cache_manager.check_auto_cache_updates()
                except Exception as exc:
                    logger.warning("Scheduled anime auto-cache loop warning: %s", exc)

    auto_scan_task = asyncio.create_task(_hourly_comic_scan_loop())
    auto_cache_task = asyncio.create_task(_anime_auto_cache_loop())
    try:
        yield
    finally:
        stop_evt.set()
        auto_scan_task.cancel()
        auto_cache_task.cancel()
        await cache_manager.stop()
        await sniffer.close()
        await anime_bangumi.close_clients()
        await anime_proxy.close_clients()


app = FastAPI(title="方隅影院 Vamos Cinema", version="2.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Range", "Accept-Ranges", "Content-Length"],
)

app.include_router(anime_router)


def _unlocked(user: dict[str, Any], x_private_token: Optional[str] = None, pt: Optional[str] = None) -> bool:
    if not user.get("can_access_private"):
        return False
    return is_private_unlocked(x_private_token or pt)


def _format_audio_label(a: dict[str, Any]) -> str:
    lang_map = {"chi": "中文/国语", "zho": "中文/国语", "zh": "中文", "eng": "英语", "jpn": "日语", "kor": "韩语", "und": "默认"}
    lang = lang_map.get((a.get("language") or "").lower(), a.get("language") or "")
    title = (a.get("title") or "").strip()
    codec = (a.get("codec") or "").upper()
    ch = a.get("channels") or 0
    ch_txt = "5.1" if ch == 6 else ("7.1" if ch == 8 else ("2.0" if ch == 2 else (f"{ch}ch" if ch else "")))
    parts = [p for p in (title or lang or f"音轨 {a.get('order', 0) + 1}", codec, ch_txt) if p]
    return " · ".join(parts)


def _format_sub_label(s: dict[str, Any]) -> str:
    lang_map = {"chi": "中文", "zho": "中文", "zh": "中文", "eng": "英文", "jpn": "日文", "kor": "韩文"}
    title = (s.get("title") or "").strip()
    lang = lang_map.get((s.get("language") or "").lower(), s.get("language") or "")
    codec = (s.get("codec") or "").lower()
    tag = "PGS图形" if "pgs" in codec else ("ASS" if codec in ("ass", "ssa") else ("SRT" if codec in ("subrip", "srt") else codec.upper()))
    base = title or lang or f"内封字幕 {s.get('order', 0) + 1}"
    return f"{base} ({tag})" if tag else base


def _serialize_file(row: Any, progress_row: Optional[Any] = None, pt: Optional[str] = None) -> dict[str, Any]:
    streams = json.loads(row["streams_json"] or "{}")
    ext_subs = json.loads(row["ext_subs_json"] or "[]")
    audio_list = [
        {
            "index": a["index"],
            "order": a["order"],
            "codec": a["codec"],
            "channels": a["channels"],
            "language": a.get("language", ""),
            "title": a.get("title", ""),
            "label": _format_audio_label(a),
        }
        for a in (streams.get("audio") or [])
    ]

    subtitles = []
    q = f"?pt={pt}" if pt else ""
    for es in ext_subs:
        subtitles.append(
            {
                "key": es["key"],
                "source": "external",
                "is_text": True,
                "language": es.get("language", "und"),
                "label": es.get("label", es["name"]),
                "vtt_url": f"/api/subtitle/{row['id']}/{es['key']}.vtt{q}",
                "raw_url": f"/api/subtitle/{row['id']}/{es['key']}.raw{q}",
            }
        )
    for ins in (streams.get("subtitles") or []):
        key = f"int_{ins['index']}"
        subtitles.append(
            {
                "key": key,
                "source": "internal",
                "stream_index": ins["index"],
                "codec": ins["codec"],
                "is_text": bool(ins.get("is_text")),
                "language": ins.get("language", "und"),
                "label": _format_sub_label(ins),
                "vtt_url": f"/api/subtitle/{row['id']}/{key}.vtt{q}" if ins.get("is_text") else "",
                "raw_url": "",
            }
        )

    label_totals: dict[str, int] = {}
    for sub in subtitles:
        lbl = sub["label"]
        label_totals[lbl] = label_totals.get(lbl, 0) + 1
    label_seen: dict[str, int] = {}
    for sub in subtitles:
        lbl = sub["label"]
        if label_totals[lbl] > 1:
            idx = label_seen.get(lbl, 0) + 1
            label_seen[lbl] = idx
            if " (" in lbl:
                head, tail = lbl.split(" (", 1)
                sub["label"] = f"{head} #{idx} ({tail}"
            else:
                sub["label"] = f"{lbl} #{idx}"

    pos = float(progress_row["position_sec"]) if progress_row else 0.0
    dur = float(row["duration"] or (progress_row["duration_sec"] if progress_row else 0.0))
    pct = round(min(100.0, (pos / dur) * 100.0), 1) if dur > 0 and pos > 0 else 0.0

    return {
        "id": row["id"],
        "item_id": row["item_id"],
        "file_name": row["file_name"],
        "episode_title": row["episode_title"],
        "season_num": row["season_num"],
        "episode_num": row["episode_num"],
        "file_size": row["file_size"],
        "duration": dur,
        "width": row["width"],
        "height": row["height"],
        "video_codec": row["video_codec"],
        "video_profile": row["video_profile"],
        "audio_codec": row["audio_codec"],
        "container": row["container"],
        "web_direct": bool(row["web_direct"]),
        "web_remux": bool(row["web_remux"]),
        "audio_tracks": audio_list,
        "subtitles": subtitles,
        "thumb_url": f"/api/image/thumb/{row['id']}{q}" if row["thumb_path"] else "",
        "stream_url": f"/api/stream/{row['id']}{q}",
        "webstream_url": f"/api/webstream/{row['id']}{q}",
        "progress": {
            "position_sec": pos,
            "duration_sec": dur,
            "percent": pct,
            "completed": bool(progress_row["completed"]) if progress_row else False,
            "audio_index": progress_row["audio_index"] if progress_row else None,
            "subtitle_key": progress_row["subtitle_key"] if progress_row else "",
            "updated_at": progress_row["updated_at"] if progress_row else 0,
        },
    }


def _serialize_item(
    row: Any,
    progress_info: Optional[dict[str, Any]] = None,
    pt: Optional[str] = None,
    lib_meta: Optional[dict[str, dict[str, Any]]] = None,
) -> dict[str, Any]:
    q = f"&pt={pt}" if pt else ""
    q_only = f"?pt={pt}" if pt else ""
    meta_map = lib_meta if lib_meta is not None else get_all_library_meta()
    lib = meta_map.get(row["library_key"])
    return {
        "id": row["id"],
        "library_key": row["library_key"],
        "library_label": lib["label"] if lib else row["library_key"],
        "kind": row["kind"],
        "is_private": bool(row["is_private"]),
        "title": row["title"],
        "original_title": row["original_title"],
        "year": row["year"],
        "overview": row["overview"],
        "rating": row["rating"],
        "cover_aspect": row["cover_aspect"] or "wide",
        "cover_url": f"/api/image/item/{row['id']}?type=cover&v={row['updated_at']}{q}" if row["cover_path"] else "",
        "backdrop_url": f"/api/image/item/{row['id']}?type=backdrop&v={row['updated_at']}{q}" if row["backdrop_path"] else "",
        "file_count": row["file_count"],
        "total_duration": row["total_duration"],
        "added_at": row["added_at"],
        "updated_at": row["updated_at"],
        "tmdb_id": row["tmdb_id"],
        "progress": progress_info,
        "detail_url": f"/api/items/{row['id']}{q_only}",
    }


# ---------- Auth & Multi-User Accounts ----------

class LoginBody(BaseModel):
    username: str
    password: str


class ChangePasswordBody(BaseModel):
    old_password: str
    new_password: str


class AdminCreateUserBody(BaseModel):
    username: str
    password: str
    display_name: str = ""
    role: str = "member"
    can_access_private: bool = False


class AdminUpdateUserBody(BaseModel):
    display_name: Optional[str] = None
    password: Optional[str] = None
    can_access_private: Optional[bool] = None
    is_active: Optional[bool] = None


@app.post("/api/auth/login")
def api_auth_login(body: LoginBody, request: Request):
    user = authenticate_user(body.username, body.password)
    if not user:
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    token, expires_at = create_session(user["id"], request.headers.get("user-agent", ""))
    resp = JSONResponse({"ok": True, "user": user, "token": token, "expires_at": expires_at})
    is_https = request.headers.get("x-forwarded-proto") == "https" or request.url.scheme == "https"
    resp.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=is_https,
        path="/",
    )
    return resp


@app.post("/api/auth/logout")
def api_auth_logout(request: Request):
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        auth = request.headers.get("authorization") or ""
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
    delete_session(token)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return resp


@app.get("/api/auth/me")
def api_auth_me(user: dict[str, Any] = Depends(get_current_user)):
    return {"authenticated": True, "user": user}


@app.post("/api/auth/password")
def api_auth_change_password(
    body: ChangePasswordBody,
    user: dict[str, Any] = Depends(get_current_user),
):
    try:
        ok = change_own_password(user["id"], body.old_password, body.new_password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not ok:
        raise HTTPException(status_code=403, detail="原密码错误")
    return {"ok": True}


@app.get("/api/admin/users")
def api_admin_list_users(user: dict[str, Any] = Depends(require_admin)):
    return {"users": list_users()}


@app.post("/api/admin/users")
def api_admin_create_user(body: AdminCreateUserBody, user: dict[str, Any] = Depends(require_admin)):
    try:
        created = create_user(
            username=body.username,
            password=body.password,
            display_name=body.display_name,
            role=body.role,
            can_access_private=body.can_access_private,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True, "user": created}


@app.put("/api/admin/users/{user_id}")
def api_admin_update_user(
    user_id: int,
    body: AdminUpdateUserBody,
    user: dict[str, Any] = Depends(require_admin),
):
    try:
        updated = update_user(
            user_id,
            display_name=body.display_name,
            password=body.password,
            can_access_private=body.can_access_private,
            is_active=body.is_active,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True, "user": updated}


@app.delete("/api/admin/users/{user_id}")
def api_admin_delete_user(user_id: int, user: dict[str, Any] = Depends(require_admin)):
    if user_id == user["id"]:
        raise HTTPException(status_code=400, detail="不能删除当前登录账号")
    try:
        delete_user(user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True}


# ---------- Health & Scan ----------

def _combined_scan_status() -> dict[str, Any]:
    st = dict(get_scan_status())
    cst = get_comic_scan_status()
    st["running"] = bool(st.get("running") or cst.get("running"))
    st["comic_scan"] = cst
    return st


@app.get("/api/health")
def api_health():
    return {
        "ok": True,
        "name": "方隅影院",
        "version": "2.0.0",
        "hw_accel": get_hw_accel_mode(),
        "nvenc": check_nvenc_available(),
        "vaapi": check_vaapi_available(),
        "scan": _combined_scan_status(),
    }


@app.post("/api/scan")
def api_trigger_scan(user: dict[str, Any] = Depends(require_admin)):
    started = trigger_scan_async(generate_thumbs=True)
    trigger_comic_scan_async()
    return {"started": started, "status": _combined_scan_status()}


@app.get("/api/scan/status")
def api_scan_status(user: dict[str, Any] = Depends(get_current_user)):
    return _combined_scan_status()


# ---------- Private PIN & Settings ----------

class UnlockBody(BaseModel):
    pin: str


class ChangePinBody(BaseModel):
    old_pin: str
    new_pin: str


class SettingsBody(BaseModel):
    tmdb_api_key: Optional[str] = None
    anime_auto_cache_on_watch: Optional[bool] = None


@app.post("/api/private/unlock")
def api_private_unlock(body: UnlockBody, user: dict[str, Any] = Depends(get_current_user)):
    if not user.get("can_access_private"):
        raise HTTPException(status_code=403, detail="当前账号无权访问私密片库")
    if not verify_pin(body.pin):
        raise HTTPException(status_code=403, detail="PIN 码错误")
    token, expires_at = issue_private_token()
    return {"unlocked": True, "token": token, "expires_at": expires_at}


@app.get("/api/private/status")
def api_private_status(
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    return {"unlocked": _unlocked(user, x_private_token, pt), "can_access_private": bool(user.get("can_access_private"))}


@app.post("/api/private/pin")
def api_change_pin(body: ChangePinBody, user: dict[str, Any] = Depends(require_admin)):
    try:
        ok = change_pin(body.old_pin, body.new_pin)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not ok:
        raise HTTPException(status_code=403, detail="原 PIN 码错误")
    return {"ok": True}


@app.get("/api/settings")
def api_get_settings(user: dict[str, Any] = Depends(get_current_user)):
    with db_session() as conn:
        tmdb_key = get_setting(conn, "tmdb_api_key", "")
        auto_cache_watch = get_setting(conn, "anime_auto_cache_on_watch", "1") != "0"
    return {
        "has_tmdb_key": bool(tmdb_key),
        "hw_accel": get_hw_accel_mode(),
        "nvenc": check_nvenc_available(),
        "vaapi": check_vaapi_available(),
        "media_root": str(MEDIA_ROOT),
        "anime_cache_dir": str(ANIME_CACHE_DIR),
        "anime_cache_max_gb": ANIME_CACHE_MAX_GB,
        "anime_auto_cache_on_watch": auto_cache_watch,
        "clash_proxy": CLASH_PROXY_URL,
    }


@app.put("/api/settings")
def api_update_settings(body: SettingsBody, user: dict[str, Any] = Depends(require_admin)):
    with db_session() as conn:
        if body.tmdb_api_key is not None:
            set_setting(conn, "tmdb_api_key", body.tmdb_api_key.strip())
        if body.anime_auto_cache_on_watch is not None:
            set_setting(conn, "anime_auto_cache_on_watch", "1" if body.anime_auto_cache_on_watch else "0")
    return {"ok": True}


# ---------- Libraries & Items ----------

@app.get("/api/libraries")
def api_libraries(
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    unlocked = _unlocked(user, x_private_token, pt)
    lib_meta = get_all_library_meta()
    custom_libs = list_custom_libraries(only_enabled=True)
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT library_key, is_private, COUNT(*) AS item_count, SUM(file_count) AS file_count
            FROM media_items
            WHERE (? = 1 OR is_private = 0)
            GROUP BY library_key, is_private
            """,
            (int(unlocked),),
        ).fetchall()

    counts: dict[str, tuple[int, int, bool]] = {}
    for r in rows:
        k = r["library_key"]
        prev_ic, prev_fc, prev_priv = counts.get(k, (0, 0, False))
        counts[k] = (prev_ic + int(r["item_count"] or 0), prev_fc + int(r["file_count"] or 0), prev_priv or bool(r["is_private"]))

    ordered_keys = ["movie", "anime"] + (["fc2", "jaav"] if unlocked else [])
    for cl in custom_libs:
        if cl["lib_key"] not in ordered_keys:
            if not cl["is_private"] or unlocked:
                ordered_keys.append(cl["lib_key"])
    for k in counts:
        if k not in ordered_keys:
            ordered_keys.append(k)

    libs = []
    for k in ordered_keys:
        meta = lib_meta.get(k)
        if k == "anime" and k not in counts:
            ld = LIB_BY_KEY["anime"]
            libs.append(
                {
                    "key": ld.key,
                    "label": ld.label,
                    "kind": ld.kind,
                    "is_private": False,
                    "item_count": 0,
                    "file_count": 0,
                }
            )
            continue
        if k not in counts:
            if meta and not meta.get("is_builtin") and meta.get("enabled"):
                is_priv = bool(meta["is_private"])
                if is_priv and not unlocked:
                    continue
                libs.append(
                    {
                        "key": k,
                        "label": meta["label"],
                        "kind": meta["kind"],
                        "is_private": is_priv,
                        "item_count": 0,
                        "file_count": 0,
                    }
                )
            continue
        ic, fc, is_priv = counts[k]
        if meta and not meta.get("is_builtin"):
            if not meta.get("enabled"):
                continue
            is_priv = bool(meta["is_private"])
        if is_priv and not unlocked:
            continue
        libs.append(
            {
                "key": k,
                "label": meta["label"] if meta else k,
                "kind": meta["kind"] if meta else "movie",
                "is_private": is_priv,
                "item_count": ic,
                "file_count": fc,
            }
        )
    return {"unlocked": unlocked, "libraries": libs}


# ---------- Admin Custom Media Directories ----------

class MediaLibraryCreateBody(BaseModel):
    label: str
    root_path: str
    kind: str = "movie"  # movie | series | clip
    is_private: bool = False
    enabled: bool = True


class MediaLibraryUpdateBody(BaseModel):
    label: Optional[str] = None
    root_path: Optional[str] = None
    kind: Optional[str] = None
    is_private: Optional[bool] = None
    enabled: Optional[bool] = None


@app.get("/api/admin/fs/browse")
def api_admin_browse_dir(
    path: str = Query(default="/data"),
    user: dict[str, Any] = Depends(require_admin),
):
    raw = (path or "/").strip() or "/"
    target = Path(raw)
    if not target.is_absolute():
        raise HTTPException(status_code=400, detail="请输入绝对路径（如 /data）")
    try:
        resolved = target.resolve()
    except OSError as exc:
        raise HTTPException(status_code=400, detail=f"无效路径: {exc}")
    if not resolved.exists() or not resolved.is_dir():
        raise HTTPException(status_code=404, detail=f"目录不存在：{resolved}")
    subdirs = []
    try:
        for entry in sorted(resolved.iterdir(), key=lambda p: p.name.lower()):
            if entry.name.startswith("."):
                continue
            try:
                if entry.is_dir():
                    subdirs.append({"name": entry.name, "path": str(entry)})
            except OSError:
                continue
    except PermissionError:
        raise HTTPException(status_code=403, detail=f"无权限读取目录：{resolved}")
    parent = str(resolved.parent) if resolved.parent != resolved else ""
    return {"path": str(resolved), "parent": parent, "dirs": subdirs[:200]}


@app.get("/api/admin/libraries")
def api_admin_list_libraries(user: dict[str, Any] = Depends(require_admin)):
    with db_session() as conn:
        cnt_rows = conn.execute(
            "SELECT library_key, COUNT(*) AS item_count, SUM(file_count) AS file_count FROM media_items GROUP BY library_key"
        ).fetchall()
    cnt_map = {r["library_key"]: (int(r["item_count"] or 0), int(r["file_count"] or 0)) for r in cnt_rows}

    builtins = []
    for ld in LIB_BY_KEY.values():
        p = MEDIA_ROOT / ld.folder
        ic, fc = cnt_map.get(ld.key, (0, 0))
        builtins.append(
            {
                "key": ld.key,
                "label": ld.label,
                "root_path": str(p),
                "kind": ld.kind,
                "is_private": bool(ld.is_private),
                "exists": p.is_dir(),
                "item_count": ic,
                "file_count": fc,
            }
        )

    customs = []
    for row in list_custom_libraries(only_enabled=False):
        ic, fc = cnt_map.get(row["lib_key"], (0, 0))
        customs.append(
            {
                "id": int(row["id"]),
                "key": row["lib_key"],
                "label": row["label"],
                "root_path": row["root_path"],
                "kind": row["kind"] or "movie",
                "is_private": bool(row["is_private"]),
                "enabled": bool(row["enabled"]),
                "exists": Path(row["root_path"]).is_dir(),
                "item_count": ic,
                "file_count": fc,
                "created_at": int(row["created_at"] or 0),
                "updated_at": int(row["updated_at"] or 0),
            }
        )
    return {"media_root": str(MEDIA_ROOT), "builtins": builtins, "customs": customs}


@app.post("/api/admin/libraries")
def api_admin_create_library(body: MediaLibraryCreateBody, user: dict[str, Any] = Depends(require_admin)):
    label = (body.label or "").strip()
    raw_path = (body.root_path or "").strip()
    kind = (body.kind or "movie").strip().lower()
    if not label or len(label) > 32:
        raise HTTPException(status_code=400, detail="目录名称需为 1~32 个字符")
    if kind not in ("movie", "series", "clip"):
        raise HTTPException(status_code=400, detail="类型仅支持 movie / series / clip")
    if not raw_path:
        raise HTTPException(status_code=400, detail="请填写服务器绝对路径")
    p = Path(raw_path)
    if not p.is_absolute():
        raise HTTPException(status_code=400, detail="必须填写服务器上的绝对路径（例如 /data/movies）")
    try:
        resolved = p.resolve()
    except OSError as exc:
        raise HTTPException(status_code=400, detail=f"无效路径: {exc}")
    if not resolved.exists() or not resolved.is_dir():
        raise HTTPException(status_code=400, detail=f"目录不存在或不是文件夹：{resolved}")
    if resolved == MEDIA_ROOT.resolve():
        raise HTTPException(status_code=400, detail="不能重复添加媒体根目录本身，请选择具体子目录或其他磁盘路径")

    norm_path = str(resolved)
    slug = re.sub(r"[^a-z0-9]+", "_", resolved.name.lower()).strip("_")[:18] or "dir"
    short_hash = hashlib.md5(norm_path.encode("utf-8")).hexdigest()[:6]
    lib_key = f"custom_{slug}_{short_hash}"
    now = int(time.time())

    with db_session() as conn:
        dup = conn.execute("SELECT id, label FROM media_libraries WHERE root_path = ?", (norm_path,)).fetchone()
        if dup:
            raise HTTPException(status_code=409, detail=f"该目录已添加为「{dup['label']}」")
        cur = conn.execute(
            """
            INSERT INTO media_libraries(lib_key, label, root_path, kind, is_private, enabled, sort_order, created_at, updated_at)
            VALUES(?, ?, ?, ?, ?, ?, 100, ?, ?)
            """,
            (lib_key, label, norm_path, kind, int(body.is_private), int(body.enabled), now, now),
        )
        new_id = int(cur.lastrowid)

    started = trigger_scan_async(generate_thumbs=True)
    return {
        "ok": True,
        "id": new_id,
        "key": lib_key,
        "root_path": norm_path,
        "scan_started": started,
    }


@app.put("/api/admin/libraries/{lib_id}")
def api_admin_update_library(lib_id: int, body: MediaLibraryUpdateBody, user: dict[str, Any] = Depends(require_admin)):
    with db_session() as conn:
        row = conn.execute("SELECT * FROM media_libraries WHERE id = ?", (lib_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="目录配置不存在")
        label = row["label"] if body.label is None else body.label.strip()
        if not label or len(label) > 32:
            raise HTTPException(status_code=400, detail="目录名称需为 1~32 个字符")
        kind = row["kind"] if body.kind is None else body.kind.strip().lower()
        if kind not in ("movie", "series", "clip"):
            raise HTTPException(status_code=400, detail="类型仅支持 movie / series / clip")
        root_path = row["root_path"]
        need_rescan = False
        if body.root_path is not None and body.root_path.strip() != row["root_path"]:
            p = Path(body.root_path.strip())
            if not p.is_absolute():
                raise HTTPException(status_code=400, detail="必须填写服务器绝对路径")
            resolved = p.resolve()
            if not resolved.exists() or not resolved.is_dir():
                raise HTTPException(status_code=400, detail=f"目录不存在或不是文件夹：{resolved}")
            root_path = str(resolved)
            dup = conn.execute(
                "SELECT id, label FROM media_libraries WHERE root_path = ? AND id != ?",
                (root_path, lib_id),
            ).fetchone()
            if dup:
                raise HTTPException(status_code=409, detail=f"该目录已添加为「{dup['label']}」")
            need_rescan = True

        is_private = int(row["is_private"]) if body.is_private is None else int(body.is_private)
        enabled = int(row["enabled"]) if body.enabled is None else int(body.enabled)
        if enabled != int(row["enabled"]):
            need_rescan = True

        now = int(time.time())
        conn.execute(
            """
            UPDATE media_libraries
            SET label=?, root_path=?, kind=?, is_private=?, enabled=?, updated_at=?
            WHERE id=?
            """,
            (label, root_path, kind, is_private, enabled, now, lib_id),
        )
        conn.execute(
            "UPDATE media_items SET is_private=?, kind=? WHERE library_key=?",
            (is_private, kind, row["lib_key"]),
        )
        if not enabled:
            conn.execute("DELETE FROM media_items WHERE library_key = ?", (row["lib_key"],))

    scan_started = trigger_scan_async(generate_thumbs=True) if need_rescan else False
    return {"ok": True, "scan_started": scan_started}


@app.delete("/api/admin/libraries/{lib_id}")
def api_admin_delete_library(lib_id: int, user: dict[str, Any] = Depends(require_admin)):
    with db_session() as conn:
        row = conn.execute("SELECT * FROM media_libraries WHERE id = ?", (lib_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="目录配置不存在")
        conn.execute("DELETE FROM media_items WHERE library_key = ?", (row["lib_key"],))
        conn.execute("DELETE FROM media_libraries WHERE id = ?", (lib_id,))
    return {"ok": True}


@app.get("/api/continue")
def api_continue_watching(
    limit: int = Query(default=12, ge=1, le=50),
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    token = x_private_token or pt
    unlocked = _unlocked(user, x_private_token, pt)
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT p.*, f.episode_title, f.season_num, f.episode_num, f.duration AS f_duration,
                   f.width, f.height, f.video_codec, f.video_profile, f.web_direct, f.web_remux,
                   f.thumb_path,
                   i.id AS item_id, i.title AS item_title, i.library_key, i.kind, i.is_private,
                   i.cover_path, i.backdrop_path, i.file_count, i.updated_at AS item_updated_at
            FROM play_progress p
            JOIN media_files f ON f.id = p.file_id
            JOIN media_items i ON i.id = p.item_id
            WHERE p.user_id = ? AND p.completed = 0 AND p.position_sec >= 5
              AND (? = 1 OR i.is_private = 0)
            ORDER BY p.updated_at DESC
            LIMIT ?
            """,
            (user["id"], int(unlocked), limit),
        ).fetchall()

    seen_items: set[int] = set()
    items = []
    q = f"?pt={token}" if (unlocked and token) else ""
    q_amp = f"&pt={token}" if (unlocked and token) else ""
    for r in rows:
        if r["item_id"] in seen_items:
            continue
        seen_items.add(r["item_id"])
        dur = float(r["f_duration"] or r["duration_sec"] or 0)
        pos = float(r["position_sec"] or 0)
        pct = round(min(100.0, (pos / dur) * 100.0), 1) if dur > 0 else 0.0
        thumb_url = (
            f"/api/image/thumb/{r['file_id']}{q}"
            if r["thumb_path"]
            else (f"/api/image/item/{r['item_id']}?type=cover&v={r['item_updated_at']}{q_amp}" if r["cover_path"] else "")
        )
        items.append(
            {
                "item_id": r["item_id"],
                "file_id": r["file_id"],
                "title": r["item_title"],
                "episode_title": r["episode_title"],
                "file_count": r["file_count"],
                "library_key": r["library_key"],
                "kind": r["kind"],
                "is_private": bool(r["is_private"]),
                "position_sec": pos,
                "duration_sec": dur,
                "percent": pct,
                "width": r["width"],
                "height": r["height"],
                "video_codec": r["video_codec"],
                "thumb_url": thumb_url,
                "updated_at": r["updated_at"],
            }
        )
    return {"items": items}


@app.get("/api/items")
def api_list_items(
    library: str = Query(default="all"),
    q: str = Query(default=""),
    sort: str = Query(default="recent"),
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    token = x_private_token or pt
    unlocked = _unlocked(user, x_private_token, pt)

    where = ["(? = 1 OR is_private = 0)"]
    params: list[Any] = [int(unlocked)]

    if library == "public":
        where.append("is_private = 0")
    elif library == "private":
        if not unlocked:
            return {"items": [], "unlocked": False}
        where.append("is_private = 1")
    elif library and library != "all":
        where.append("library_key = ?")
        params.append(library)

    if q.strip():
        like = f"%{q.strip()}%"
        where.append("(title LIKE ? OR original_title LIKE ? OR folder_rel LIKE ?)")
        params.extend([like, like, like])

    order_sql = "title COLLATE NOCASE ASC" if sort == "title" else "added_at DESC, id DESC"
    sql = f"SELECT * FROM media_items WHERE {' AND '.join(where)} ORDER BY {order_sql}"

    with db_session() as conn:
        rows = conn.execute(sql, params).fetchall()
        prog_rows = conn.execute(
            """
            SELECT p.item_id, p.file_id, p.position_sec, p.duration_sec, p.completed, p.updated_at,
                   f.episode_title
            FROM play_progress p
            JOIN media_files f ON f.id = p.file_id
            WHERE p.user_id = ?
            ORDER BY p.updated_at DESC
            """,
            (user["id"],),
        ).fetchall()

    latest_prog: dict[int, dict[str, Any]] = {}
    for pr in prog_rows:
        iid = pr["item_id"]
        if iid not in latest_prog:
            dur = float(pr["duration_sec"] or 0)
            pos = float(pr["position_sec"] or 0)
            latest_prog[iid] = {
                "file_id": pr["file_id"],
                "episode_title": pr["episode_title"],
                "position_sec": pos,
                "duration_sec": dur,
                "percent": round(min(100.0, (pos / dur) * 100.0), 1) if dur > 0 else 0.0,
                "completed": bool(pr["completed"]),
                "updated_at": pr["updated_at"],
            }

    pt_out = token if unlocked else None
    return {
        "unlocked": unlocked,
        "items": [_serialize_item(r, latest_prog.get(r["id"]), pt=pt_out) for r in rows],
    }


@app.get("/api/feed")
def api_video_feed(
    libraries: str = Query(default=""),
    shuffle: bool = Query(default=True),
    limit: int = Query(default=120, ge=1, le=300),
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    token = x_private_token or pt
    unlocked = _unlocked(user, x_private_token, pt)

    req_libs = [s.strip().lower() for s in libraries.split(",") if s.strip()]
    where = ["(? = 1 OR i.is_private = 0)"]
    params: list[Any] = [int(unlocked)]

    if req_libs:
        placeholders = ",".join("?" for _ in req_libs)
        where.append(f"i.library_key IN ({placeholders})")
        params.extend(req_libs)

    sql = f"""
        SELECT f.*, i.title AS item_title, i.library_key, i.kind, i.is_private,
               i.file_count, i.cover_path, i.updated_at AS item_updated_at
        FROM media_files f
        JOIN media_items i ON i.id = f.item_id
        WHERE {' AND '.join(where)}
        ORDER BY i.added_at DESC, f.item_id DESC, f.season_num ASC, f.episode_num ASC
    """
    with db_session() as conn:
        rows = conn.execute(sql, params).fetchall()

    pt_out = token if unlocked else None
    q_amp = f"&pt={pt_out}" if pt_out else ""

    lib_meta = get_all_library_meta()
    entries = []
    for r in rows:
        sf = _serialize_file(r, progress_row=None, pt=pt_out)
        lib = lib_meta.get(r["library_key"])
        thumb = (
            sf["thumb_url"]
            or (f"/api/image/item/{r['item_id']}?type=cover&v={r['item_updated_at']}{q_amp}" if r["cover_path"] else "")
        )
        entries.append(
            {
                "item_id": r["item_id"],
                "file_id": r["id"],
                "title": r["item_title"],
                "episode_title": r["episode_title"],
                "file_count": r["file_count"],
                "library_key": r["library_key"],
                "library_label": lib["label"] if lib else r["library_key"],
                "is_private": bool(r["is_private"]),
                "duration": sf["duration"],
                "width": sf["width"],
                "height": sf["height"],
                "video_codec": sf["video_codec"],
                "stream_url": sf["stream_url"],
                "thumb_url": thumb,
                "audio_tracks": sf["audio_tracks"],
                "subtitles": sf["subtitles"],
            }
        )

    if shuffle:
        random.shuffle(entries)
    return {"unlocked": unlocked, "total": len(entries), "items": entries[:limit]}


@app.get("/api/items/{item_id}")
def api_item_detail(
    item_id: int,
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    token = x_private_token or pt
    unlocked = _unlocked(user, x_private_token, pt)
    with db_session() as conn:
        item = conn.execute("SELECT * FROM media_items WHERE id = ?", (item_id,)).fetchone()
        if not item:
            raise HTTPException(status_code=404, detail="影片不存在")
        if item["is_private"] and not unlocked:
            raise HTTPException(status_code=403, detail="私密片库未解锁")

        files = conn.execute(
            "SELECT * FROM media_files WHERE item_id = ? ORDER BY season_num ASC, episode_num ASC, file_name ASC",
            (item_id,),
        ).fetchall()
        prog_rows = conn.execute(
            "SELECT * FROM play_progress WHERE user_id = ? AND item_id = ?",
            (user["id"], item_id),
        ).fetchall()

    prog_by_file = {p["file_id"]: p for p in prog_rows}
    pt_out = token if unlocked else None
    serialized_files = [_serialize_file(f, prog_by_file.get(f["id"]), pt=pt_out) for f in files]

    resume_file_id = serialized_files[0]["id"] if serialized_files else None
    latest_ts = 0
    for f in serialized_files:
        u = f["progress"]["updated_at"]
        if u > latest_ts:
            latest_ts = u
            resume_file_id = f["id"]

    data = _serialize_item(item, pt=pt_out)
    data["files"] = serialized_files
    data["resume_file_id"] = resume_file_id
    return data


# ---------- Metadata Edit & TMDB Scrape (Admin) ----------

class UpdateItemMetaBody(BaseModel):
    title: str
    year: Optional[int] = None
    overview: str = ""
    rating: Optional[float] = None


class ApplyTmdbBody(BaseModel):
    tmdb_id: int
    title: str
    original_title: str = ""
    year: Optional[int] = None
    overview: str = ""
    rating: Optional[float] = None
    poster_path: str = ""
    backdrop_path: str = ""


@app.put("/api/items/{item_id}")
def api_update_item_meta(
    item_id: int,
    body: UpdateItemMetaBody,
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(require_admin),
):
    unlocked = _unlocked(user, x_private_token, pt)
    with db_session() as conn:
        item = conn.execute("SELECT * FROM media_items WHERE id = ?", (item_id,)).fetchone()
        if not item:
            raise HTTPException(status_code=404, detail="影片不存在")
        if item["is_private"] and not unlocked:
            raise HTTPException(status_code=403, detail="私密片库未解锁")
        conn.execute(
            """
            UPDATE media_items
            SET title=?, year=?, overview=?, rating=?, is_manual_meta=1, updated_at=?
            WHERE id=?
            """,
            (body.title.strip() or item["title"], body.year, body.overview.strip(), body.rating, int(time.time()), item_id),
        )
    return {"ok": True}


@app.post("/api/items/{item_id}/cover")
async def api_upload_cover(
    item_id: int,
    file: UploadFile = File(...),
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(require_admin),
):
    unlocked = _unlocked(user, x_private_token, pt)
    with db_session() as conn:
        item = conn.execute("SELECT * FROM media_items WHERE id = ?", (item_id,)).fetchone()
        if not item:
            raise HTTPException(status_code=404, detail="影片不存在")
        if item["is_private"] and not unlocked:
            raise HTTPException(status_code=403, detail="私密片库未解锁")

    raw = await file.read()
    if len(raw) > 15 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="图片不能超过 15MB")
    ext = Path(file.filename or "cover.jpg").suffix.lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp"):
        ext = ".jpg"
    COVERS_DIR.mkdir(parents=True, exist_ok=True)
    dest = COVERS_DIR / f"item_{item_id}_{hashlib.md5(raw).hexdigest()[:10]}{ext}"
    dest.write_bytes(raw)

    with db_session() as conn:
        conn.execute(
            "UPDATE media_items SET cover_path=?, cover_aspect='poster', is_manual_meta=1, updated_at=? WHERE id=?",
            (str(dest), int(time.time()), item_id),
        )
    return {"ok": True}


@app.get("/api/tmdb/search")
async def api_tmdb_search(
    q: str = Query(..., min_length=1),
    kind: str = Query(default="movie"),
    year: Optional[int] = Query(default=None),
    user: dict[str, Any] = Depends(require_admin),
):
    with db_session() as conn:
        api_key = get_setting(conn, "tmdb_api_key", "")
    if not api_key:
        raise HTTPException(status_code=400, detail="请先在「设置」中填入 TMDB API Key")
    try:
        results = await search_tmdb(api_key, q.strip(), media_type="series" if kind == "series" else "movie", year=year)
        return {"results": results}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"TMDB 查询失败：{exc}")


@app.post("/api/items/{item_id}/tmdb")
async def api_apply_tmdb(
    item_id: int,
    body: ApplyTmdbBody,
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(require_admin),
):
    unlocked = _unlocked(user, x_private_token, pt)
    with db_session() as conn:
        item = conn.execute("SELECT * FROM media_items WHERE id = ?", (item_id,)).fetchone()
        if not item:
            raise HTTPException(status_code=404, detail="影片不存在")
        if item["is_private"] and not unlocked:
            raise HTTPException(status_code=403, detail="私密片库未解锁")

    poster_local = item["cover_path"]
    backdrop_local = item["backdrop_path"]
    try:
        if body.poster_path:
            poster_local = await download_tmdb_image(body.poster_path, "w500")
        if body.backdrop_path:
            backdrop_local = await download_tmdb_image(body.backdrop_path, "w1280")
    except Exception as exc:
        logger.warning("TMDB image download warning: %s", exc)

    with db_session() as conn:
        conn.execute(
            """
            UPDATE media_items
            SET title=?, original_title=?, year=?, overview=?, rating=?, tmdb_id=?,
                cover_path=?, backdrop_path=?, cover_aspect='poster', is_manual_meta=1, updated_at=?
            WHERE id=?
            """,
            (
                body.title.strip() or item["title"],
                body.original_title.strip() or item["original_title"],
                body.year,
                body.overview.strip(),
                body.rating,
                body.tmdb_id,
                poster_local,
                backdrop_local,
                int(time.time()),
                item_id,
            ),
        )
    return {"ok": True}


# ---------- Images ----------

@app.get("/api/image/item/{item_id}")
def api_item_image(
    item_id: int,
    type: str = Query(default="cover"),
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    unlocked = _unlocked(user, x_private_token, pt)
    with db_session() as conn:
        item = conn.execute("SELECT is_private, cover_path, backdrop_path FROM media_items WHERE id = ?", (item_id,)).fetchone()
    if not item:
        raise HTTPException(status_code=404)
    if item["is_private"] and not unlocked:
        raise HTTPException(status_code=403)
    target = item["backdrop_path"] if type == "backdrop" and item["backdrop_path"] else item["cover_path"]
    if not target or not Path(target).exists():
        raise HTTPException(status_code=404)
    return FileResponse(target, headers={"Cache-Control": "public, max-age=86400"})


@app.get("/api/image/thumb/{file_id}")
def api_file_thumb(
    file_id: int,
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    unlocked = _unlocked(user, x_private_token, pt)
    with db_session() as conn:
        row = conn.execute(
            """
            SELECT f.thumb_path, i.is_private
            FROM media_files f JOIN media_items i ON i.id = f.item_id
            WHERE f.id = ?
            """,
            (file_id,),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404)
    if row["is_private"] and not unlocked:
        raise HTTPException(status_code=403)
    if not row["thumb_path"] or not Path(row["thumb_path"]).exists():
        raise HTTPException(status_code=404)
    return FileResponse(row["thumb_path"], headers={"Cache-Control": "public, max-age=86400"})


# ---------- Streaming & Subtitles ----------

def _load_file_for_access(file_id: int, unlocked: bool) -> tuple[Any, Path]:
    with db_session() as conn:
        row = conn.execute(
            """
            SELECT f.*, i.is_private
            FROM media_files f JOIN media_items i ON i.id = f.item_id
            WHERE f.id = ?
            """,
            (file_id,),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="视频文件不存在")
    if row["is_private"] and not unlocked:
        raise HTTPException(status_code=403, detail="私密片库未解锁")
    video_path = resolve_media_path(row["rel_path"])
    if not video_path:
        raise HTTPException(status_code=404, detail="磁盘上找不到该视频文件")
    return row, video_path


@app.api_route("/api/stream/{file_id}", methods=["GET", "HEAD"])
async def api_direct_stream(
    file_id: int,
    request: Request,
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    unlocked = _unlocked(user, x_private_token, pt)
    _, video_path = _load_file_for_access(file_id, unlocked)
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


@app.get("/api/webstream/{file_id}")
async def api_web_stream(
    file_id: int,
    request: Request,
    start: float = Query(default=0.0, ge=0.0),
    audio: Optional[int] = Query(default=None),
    burn_sub: Optional[int] = Query(default=None),
    quality: str = Query(default="original"),
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    unlocked = _unlocked(user, x_private_token, pt)
    row, video_path = _load_file_for_access(file_id, unlocked)
    q = (quality or "original").lower()

    if q == "original" and row["web_direct"] and start == 0 and audio is None and burn_sub is None:
        return await api_direct_stream(file_id, request, x_private_token, pt, user)

    cmd = build_web_stream_cmd(
        video_path=video_path,
        start_sec=start,
        web_remux=bool(row["web_remux"]) and audio is None and q == "original",
        audio_stream_index=audio,
        burn_sub_stream_index=burn_sub,
        quality=q,
    )
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )

    async def stream_gen():
        try:
            assert proc.stdout is not None
            while True:
                if await request.is_disconnected():
                    break
                chunk = await proc.stdout.read(64 * 1024)
                if not chunk:
                    break
                yield chunk
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                try:
                    await asyncio.shield(asyncio.wait_for(proc.wait(), timeout=3.0))
                except BaseException:
                    pass

    return StreamingResponse(
        stream_gen(),
        media_type="video/mp4",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/subtitle/{file_id}/{sub_key}.vtt")
def api_subtitle_vtt(
    file_id: int,
    sub_key: str,
    offset: float = Query(default=0.0, ge=0.0),
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    unlocked = _unlocked(user, x_private_token, pt)
    row, video_path = _load_file_for_access(file_id, unlocked)

    if sub_key.startswith("ext_"):
        ext_subs = json.loads(row["ext_subs_json"] or "[]")
        match = next((s for s in ext_subs if s["key"] == sub_key), None)
        if not match:
            raise HTTPException(status_code=404, detail="外挂字幕不存在")
        sub_path = resolve_media_path(match["rel_path"])
        if not sub_path:
            raise HTTPException(status_code=404, detail="字幕文件不存在")
        vtt = shift_vtt_timestamps(convert_external_subtitle_to_vtt(sub_path), offset)
        return PlainTextResponse(vtt, media_type="text/vtt; charset=utf-8")

    if sub_key.startswith("int_"):
        try:
            s_idx = int(sub_key.split("_", 1)[1])
        except ValueError:
            raise HTTPException(status_code=400, detail="无效字幕编号")
        vtt = shift_vtt_timestamps(extract_internal_subtitle_to_vtt(video_path, s_idx), offset)
        return PlainTextResponse(vtt, media_type="text/vtt; charset=utf-8")

    raise HTTPException(status_code=404, detail="未知字幕类型")


@app.get("/api/subtitle/{file_id}/{sub_key}.raw")
def api_subtitle_raw(
    file_id: int,
    sub_key: str,
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    unlocked = _unlocked(user, x_private_token, pt)
    row, _ = _load_file_for_access(file_id, unlocked)
    ext_subs = json.loads(row["ext_subs_json"] or "[]")
    match = next((s for s in ext_subs if s["key"] == sub_key), None)
    if not match:
        raise HTTPException(status_code=404, detail="外挂字幕不存在")
    sub_path = resolve_media_path(match["rel_path"])
    if not sub_path:
        raise HTTPException(status_code=404, detail="字幕文件不存在")
    mime = mimetypes.guess_type(str(sub_path))[0] or "application/x-subrip"
    return FileResponse(sub_path, media_type=mime)


# ---------- Playback Progress (Per-User) ----------

class ProgressBody(BaseModel):
    file_id: int
    position_sec: float
    duration_sec: float = 0.0
    audio_index: Optional[int] = None
    subtitle_key: str = ""


@app.post("/api/progress")
def api_save_progress(
    body: ProgressBody,
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    unlocked = _unlocked(user, x_private_token, pt)
    row, _ = _load_file_for_access(body.file_id, unlocked)
    dur = body.duration_sec if body.duration_sec > 0 else float(row["duration"] or 0)
    pos = max(0.0, body.position_sec)
    completed = 0
    if dur > 60 and (pos / dur >= 0.94 or (dur - pos) <= 45):
        completed = 1
    elif 0 < dur <= 60 and pos / dur >= 0.95:
        completed = 1

    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO play_progress(user_id, file_id, item_id, position_sec, duration_sec, completed, audio_index, subtitle_key, updated_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, file_id) DO UPDATE SET
                position_sec=excluded.position_sec,
                duration_sec=excluded.duration_sec,
                completed=excluded.completed,
                audio_index=COALESCE(excluded.audio_index, play_progress.audio_index),
                subtitle_key=CASE WHEN excluded.subtitle_key != '' THEN excluded.subtitle_key ELSE play_progress.subtitle_key END,
                updated_at=excluded.updated_at
            """,
            (user["id"], body.file_id, row["item_id"], pos, dur, completed, body.audio_index, body.subtitle_key, int(time.time())),
        )
    return {"ok": True, "completed": bool(completed)}


@app.delete("/api/progress/{file_id}")
def api_delete_progress(
    file_id: int,
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    unlocked = _unlocked(user, x_private_token, pt)
    _load_file_for_access(file_id, unlocked)
    with db_session() as conn:
        conn.execute("DELETE FROM play_progress WHERE user_id = ? AND file_id = ?", (user["id"], file_id))
    return {"ok": True}


# ---------- Local Comics Module (Per-User Progress) ----------

class ComicProgressBody(BaseModel):
    page_index: int


def _load_comic_for_access(comic_id: int, unlocked: bool) -> Any:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM comics WHERE id = ?", (comic_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="漫画不存在")
    if row["is_private"] and not unlocked:
        raise HTTPException(status_code=403, detail="私密片库未解锁")
    return row


class ComicOrderBody(BaseModel):
    content: str
    bucket_type: str = ""
    bucket_key: str = ""


def _resolve_order_target_dir(bucket_type: str = "", bucket_key: str = "") -> Path:
    priv_root = next((r for r, _lbl, priv in COMIC_ROOTS if priv), COMIC_ROOTS[-1][0])
    bt = (bucket_type or "").strip().lower()
    bk = (bucket_key or "").strip()
    if bt in ("day", "year") and bk:
        if "/" in bk or "\\" in bk or ".." in bk or bk.startswith("."):
            raise HTTPException(status_code=400, detail="非法的目录名称")
        target = (priv_root / bt / bk).resolve()
        if not str(target).startswith(str(priv_root.resolve())):
            raise HTTPException(status_code=400, detail="非法的目录路径")
        return target
    return priv_root


@app.get("/api/comics/buckets")
def api_comic_buckets(
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    unlocked = _unlocked(user, x_private_token, pt)
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT r.bucket_type, r.bucket_key, COUNT(*) AS cnt
            FROM comic_rankings r
            JOIN comics c ON c.id = r.comic_id
            WHERE (? = 1 OR c.is_private = 0)
            GROUP BY r.bucket_type, r.bucket_key
            ORDER BY r.bucket_key DESC
            """,
            (int(unlocked),),
        ).fetchall()
        total_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM comics WHERE (? = 1 OR is_private = 0)",
            (int(unlocked),),
        ).fetchone()

    days = []
    years = []
    other_count = 0
    for r in rows:
        bt = r["bucket_type"]
        bk = r["bucket_key"]
        cnt = int(r["cnt"] or 0)
        if bt == "day":
            days.append({"key": bk, "label": bk, "count": cnt})
        elif bt == "year":
            years.append({"key": bk, "label": f"{bk}年" if bk.isdigit() else bk, "count": cnt})
        else:
            other_count += cnt

    return {
        "unlocked": unlocked,
        "days": days,
        "years": years,
        "other_count": other_count,
        "total_count": int(total_row["cnt"] or 0) if total_row else 0,
    }


@app.get("/api/comics")
def api_list_comics(
    q: str = Query(default=""),
    sort: str = Query(default="rank"),
    bucket_type: str = Query(default=""),
    bucket_key: str = Query(default=""),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=0, le=200),
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    token = x_private_token or pt
    unlocked = _unlocked(user, x_private_token, pt)
    uid = user["id"]
    bt = (bucket_type or "").strip().lower()
    bk = (bucket_key or "").strip()

    with db_session() as conn:
        use_bucket = bt in ("day", "year", "other")
        if bt in ("day", "year") and not bk:
            latest = conn.execute(
                """
                SELECT r.bucket_key
                FROM comic_rankings r
                JOIN comics c ON c.id = r.comic_id
                WHERE r.bucket_type = ? AND (? = 1 OR c.is_private = 0)
                GROUP BY r.bucket_key
                ORDER BY r.bucket_key DESC
                LIMIT 1
                """,
                (bt, int(unlocked)),
            ).fetchone()
            bk = latest["bucket_key"] if latest else ""

        if use_bucket:
            where = ["r.bucket_type = ?", "r.bucket_key = ?", "(? = 1 OR c.is_private = 0)"]
            params: list[Any] = [bt, bk, int(unlocked)]
            if q.strip():
                where.append("c.title LIKE ?")
                params.append(f"%{q.strip()}%")
            where_sql = " AND ".join(where)

            if sort == "recent":
                order_sql = "CASE WHEN p.updated_at IS NOT NULL THEN 0 ELSE 1 END, COALESCE(p.updated_at, c.added_at) DESC, c.id DESC"
            elif sort == "title":
                order_sql = "c.title COLLATE NOCASE ASC, c.id ASC"
            else:
                order_sql = "CASE WHEN r.rank_order IS NOT NULL THEN 0 ELSE 1 END, r.rank_order ASC, c.added_at DESC, c.id DESC"

            total = int(
                conn.execute(
                    f"SELECT COUNT(*) AS cnt FROM comic_rankings r JOIN comics c ON c.id = r.comic_id WHERE {where_sql}",
                    params,
                ).fetchone()["cnt"]
                or 0
            )
            if page_size > 0:
                total_pages = max(1, (total + page_size - 1) // page_size)
                cur_page = min(page, total_pages)
                limit_sql = " LIMIT ? OFFSET ?"
                q_params = [uid, *params, page_size, (cur_page - 1) * page_size]
            else:
                total_pages = 1
                cur_page = 1
                limit_sql = ""
                q_params = [uid, *params]

            rows = conn.execute(
                f"""
                SELECT c.id, c.title, c.source_type, c.is_private, r.rank_order AS rank_order,
                       c.bucket_type, c.bucket_key, c.chapter_count, c.page_count, c.file_size,
                       c.cover_path, c.added_at, c.updated_at,
                       COALESCE(p.page_index, 0) AS page_index,
                       COALESCE(p.updated_at, 0) AS last_read_at
                FROM comic_rankings r
                JOIN comics c ON c.id = r.comic_id
                LEFT JOIN comic_progress p ON p.comic_id = c.id AND p.user_id = ?
                WHERE {where_sql}
                ORDER BY {order_sql}{limit_sql}
                """,
                q_params,
            ).fetchall()
        else:
            where = ["(? = 1 OR c.is_private = 0)"]
            params = [int(unlocked)]
            if q.strip():
                where.append("c.title LIKE ?")
                params.append(f"%{q.strip()}%")
            where_sql = " AND ".join(where)

            if sort == "recent":
                order_sql = "CASE WHEN p.updated_at IS NOT NULL THEN 0 ELSE 1 END, COALESCE(p.updated_at, c.added_at) DESC, c.id DESC"
            elif sort == "title":
                order_sql = "c.title COLLATE NOCASE ASC, c.id ASC"
            else:
                order_sql = "CASE WHEN c.rank_order IS NOT NULL THEN 0 ELSE 1 END, c.rank_order ASC, c.added_at DESC, c.id DESC"

            total = int(
                conn.execute(
                    f"SELECT COUNT(*) AS cnt FROM comics c WHERE {where_sql}",
                    params,
                ).fetchone()["cnt"]
                or 0
            )
            if page_size > 0:
                total_pages = max(1, (total + page_size - 1) // page_size)
                cur_page = min(page, total_pages)
                limit_sql = " LIMIT ? OFFSET ?"
                q_params = [uid, *params, page_size, (cur_page - 1) * page_size]
            else:
                total_pages = 1
                cur_page = 1
                limit_sql = ""
                q_params = [uid, *params]

            rows = conn.execute(
                f"""
                SELECT c.id, c.title, c.source_type, c.is_private, c.rank_order,
                       c.bucket_type, c.bucket_key, c.chapter_count, c.page_count, c.file_size,
                       c.cover_path, c.added_at, c.updated_at,
                       COALESCE(p.page_index, 0) AS page_index,
                       COALESCE(p.updated_at, 0) AS last_read_at
                FROM comics c
                LEFT JOIN comic_progress p ON p.comic_id = c.id AND p.user_id = ?
                WHERE {where_sql}
                ORDER BY {order_sql}{limit_sql}
                """,
                q_params,
            ).fetchall()

        coll_ids = [int(r["id"]) for r in rows if r["source_type"] == "collection" or int(r["chapter_count"] or 1) > 1]
        coll_last_map: dict[int, dict[str, Any]] = {}
        if coll_ids:
            placeholders = ",".join("?" for _ in coll_ids)
            cprows = conn.execute(
                f"""
                SELECT cp.comic_id, cp.chapter_id, cp.page_index, cp.updated_at,
                       ch.chapter_index, ch.title AS chapter_title, ch.page_count AS chapter_pages
                FROM comic_chapter_progress cp
                JOIN comic_chapters ch ON ch.id = cp.chapter_id
                WHERE cp.user_id = ? AND cp.comic_id IN ({placeholders})
                ORDER BY cp.updated_at DESC
                """,
                [uid, *coll_ids],
            ).fetchall()
            for cr in cprows:
                cid = int(cr["comic_id"])
                if cid not in coll_last_map:
                    coll_last_map[cid] = dict(cr)

    q_pt = f"&pt={token}" if (unlocked and token) else ""
    items = []
    for r in rows:
        pc = int(r["page_count"] or 0)
        pi = int(r["page_index"] or 0)
        cc = int(r["chapter_count"] or 1)
        is_coll = r["source_type"] == "collection" or cc > 1
        last_read_at = int(r["last_read_at"] or 0)
        last_ch = coll_last_map.get(int(r["id"]))
        if is_coll and last_ch:
            ch_pc = int(last_ch["chapter_pages"] or 0)
            ch_pi = int(last_ch["page_index"] or 0)
            pct = round(min(100.0, ((ch_pi + 1) / ch_pc) * 100.0), 1) if ch_pc > 0 else 0.0
            last_read_at = max(last_read_at, int(last_ch["updated_at"] or 0))
            last_ch_idx = int(last_ch["chapter_index"])
            last_ch_title = str(last_ch["chapter_title"] or "")
            pi = ch_pi
        else:
            pct = round(min(100.0, ((pi + 1) / pc) * 100.0), 1) if pc > 0 and last_read_at > 0 else 0.0
            last_ch_idx = -1
            last_ch_title = ""
        items.append(
            {
                "id": r["id"],
                "title": r["title"],
                "source_type": r["source_type"],
                "is_private": bool(r["is_private"]),
                "is_collection": is_coll,
                "chapter_count": cc,
                "bucket_type": r["bucket_type"],
                "bucket_key": r["bucket_key"],
                "rank_order": r["rank_order"],
                "page_count": pc,
                "file_size": r["file_size"],
                "page_index": pi,
                "percent": pct,
                "last_read_at": last_read_at,
                "last_chapter_index": last_ch_idx,
                "last_chapter_title": last_ch_title,
                "cover_url": f"/api/comics/{r['id']}/cover?v={r['updated_at']}{q_pt}" if r["cover_path"] else "",
            }
        )
    return {
        "unlocked": unlocked,
        "sort": sort,
        "bucket_type": bt or "all",
        "bucket_key": bk,
        "page": cur_page,
        "page_size": page_size,
        "total": total,
        "total_pages": total_pages,
        "items": items,
    }


@app.get("/api/comics/order")
def api_get_comic_order(
    bucket_type: str = Query(default=""),
    bucket_key: str = Query(default=""),
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(require_admin),
):
    if not _unlocked(user, x_private_token, pt):
        raise HTTPException(status_code=403, detail="请先解锁私密片库")
    target_dir = _resolve_order_target_dir(bucket_type, bucket_key)
    order_file = target_dir / "order.txt"
    content = order_file.read_text(encoding="utf-8", errors="replace") if order_file.is_file() else ""
    return {"path": str(order_file), "content": content}


@app.put("/api/comics/order")
def api_put_comic_order(
    body: ComicOrderBody,
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(require_admin),
):
    if not _unlocked(user, x_private_token, pt):
        raise HTTPException(status_code=403, detail="请先解锁私密片库")
    target_dir = _resolve_order_target_dir(body.bucket_type, body.bucket_key)
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / "order.txt").write_text(body.content, encoding="utf-8")
    res = scan_comics_library()
    return {"ok": True, **res}


@app.get("/api/comics/{comic_id}")
def api_comic_detail(
    comic_id: int,
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    token = x_private_token or pt
    unlocked = _unlocked(user, x_private_token, pt)
    row = _load_comic_for_access(comic_id, unlocked)
    with db_session() as conn:
        prog = conn.execute(
            "SELECT page_index, updated_at FROM comic_progress WHERE user_id = ? AND comic_id = ?",
            (user["id"], comic_id),
        ).fetchone()
    q_pt = f"&pt={token}" if (unlocked and token) else ""
    return {
        "id": row["id"],
        "title": row["title"],
        "source_type": row["source_type"],
        "is_private": bool(row["is_private"]),
        "page_count": row["page_count"],
        "file_size": row["file_size"],
        "page_index": int(prog["page_index"]) if prog else 0,
        "last_read_at": int(prog["updated_at"]) if prog else 0,
        "cover_url": f"/api/comics/{row['id']}/cover?v={row['updated_at']}{q_pt}" if row["cover_path"] else "",
    }


def _load_comic_chapter_for_access(comic_id: int, chapter_id: int, unlocked: bool) -> Any:
    _load_comic_for_access(comic_id, unlocked)
    with db_session() as conn:
        ch = conn.execute(
            "SELECT * FROM comic_chapters WHERE id = ? AND comic_id = ?",
            (chapter_id, comic_id),
        ).fetchone()
    if not ch:
        raise HTTPException(status_code=404, detail="章节不存在")
    return ch


@app.get("/api/comics/{comic_id}/chapters")
def api_comic_chapters(
    comic_id: int,
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    token = x_private_token or pt
    unlocked = _unlocked(user, x_private_token, pt)
    comic = _load_comic_for_access(comic_id, unlocked)
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT ch.id, ch.chapter_index, ch.title, ch.source_type, ch.page_count,
                   ch.file_size, ch.cover_path, ch.updated_at,
                   COALESCE(p.page_index, 0) AS page_index,
                   COALESCE(p.updated_at, 0) AS last_read_at
            FROM comic_chapters ch
            LEFT JOIN comic_chapter_progress p ON p.chapter_id = ch.id AND p.user_id = ?
            WHERE ch.comic_id = ?
            ORDER BY ch.chapter_index ASC, ch.id ASC
            """,
            (user["id"], comic_id),
        ).fetchall()

    q_pt = f"&pt={token}" if (unlocked and token) else ""
    chapters = []
    resume_chapter_id = 0
    best_read_at = 0
    for r in rows:
        pc = int(r["page_count"] or 0)
        pi = int(r["page_index"] or 0)
        lra = int(r["last_read_at"] or 0)
        pct = round(min(100.0, ((pi + 1) / pc) * 100.0), 1) if pc > 0 and lra > 0 else 0.0
        if lra > best_read_at:
            best_read_at = lra
            resume_chapter_id = int(r["id"])
        chapters.append(
            {
                "id": int(r["id"]),
                "chapter_index": int(r["chapter_index"]),
                "title": r["title"],
                "source_type": r["source_type"],
                "page_count": pc,
                "file_size": r["file_size"],
                "page_index": pi,
                "percent": pct,
                "last_read_at": lra,
                "cover_url": f"/api/comics/{comic_id}/chapters/{r['id']}/cover?v={r['updated_at']}{q_pt}" if r["cover_path"] else "",
            }
        )
    if not resume_chapter_id and chapters:
        resume_chapter_id = chapters[0]["id"]

    return {
        "id": int(comic["id"]),
        "title": comic["title"],
        "chapter_count": len(chapters),
        "page_count": int(comic["page_count"] or 0),
        "cover_url": f"/api/comics/{comic['id']}/cover?v={comic['updated_at']}{q_pt}" if comic["cover_path"] else "",
        "resume_chapter_id": resume_chapter_id,
        "chapters": chapters,
    }


@app.get("/api/comics/{comic_id}/chapters/{chapter_id}/cover")
def api_comic_chapter_cover(
    comic_id: int,
    chapter_id: int,
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    unlocked = _unlocked(user, x_private_token, pt)
    ch = _load_comic_chapter_for_access(comic_id, chapter_id, unlocked)
    if not ch["cover_path"] or not Path(ch["cover_path"]).exists():
        raise HTTPException(status_code=404)
    return FileResponse(ch["cover_path"], headers={"Cache-Control": "public, max-age=86400"})


@app.get("/api/comics/{comic_id}/chapters/{chapter_id}/page/{page_idx}")
async def api_comic_chapter_page(
    comic_id: int,
    chapter_id: int,
    page_idx: int,
    w: int = Query(default=0, ge=0, le=2400),
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    unlocked = _unlocked(user, x_private_token, pt)
    ch = _load_comic_chapter_for_access(comic_id, chapter_id, unlocked)
    pages = json.loads(ch["pages_json"] or "[]")
    if page_idx < 0 or page_idx >= len(pages):
        raise HTTPException(status_code=404, detail="页码超出范围")
    try:
        data, media_type = await asyncio.to_thread(
            read_comic_page, ch["source_type"], ch["abs_path"], pages[page_idx], w
        )
    except Exception as exc:
        logger.warning("Failed reading comic %s chapter %s page %s: %s", comic_id, chapter_id, page_idx, exc)
        raise HTTPException(status_code=404, detail="读取章节图片失败")
    return Response(
        content=data,
        media_type=media_type,
        headers={"Cache-Control": "public, max-age=604800"},
    )


@app.post("/api/comics/{comic_id}/chapters/{chapter_id}/progress")
def api_save_comic_chapter_progress(
    comic_id: int,
    chapter_id: int,
    body: ComicProgressBody,
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    unlocked = _unlocked(user, x_private_token, pt)
    ch = _load_comic_chapter_for_access(comic_id, chapter_id, unlocked)
    pc = int(ch["page_count"] or 0)
    idx = max(0, min(body.page_index, max(0, pc - 1)))
    now = int(time.time())
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO comic_chapter_progress(user_id, chapter_id, comic_id, page_index, updated_at)
            VALUES(?, ?, ?, ?, ?)
            ON CONFLICT(user_id, chapter_id) DO UPDATE SET
                page_index = excluded.page_index,
                updated_at = excluded.updated_at
            """,
            (user["id"], chapter_id, comic_id, idx, now),
        )
        conn.execute(
            """
            INSERT INTO comic_progress(user_id, comic_id, page_index, updated_at)
            VALUES(?, ?, ?, ?)
            ON CONFLICT(user_id, comic_id) DO UPDATE SET
                page_index = excluded.page_index,
                updated_at = excluded.updated_at
            """,
            (user["id"], comic_id, idx, now),
        )
    return {"ok": True, "chapter_id": chapter_id, "page_index": idx}


@app.get("/api/comics/{comic_id}/cover")
def api_comic_cover(
    comic_id: int,
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    unlocked = _unlocked(user, x_private_token, pt)
    row = _load_comic_for_access(comic_id, unlocked)
    if not row["cover_path"] or not Path(row["cover_path"]).exists():
        raise HTTPException(status_code=404)
    return FileResponse(row["cover_path"], headers={"Cache-Control": "public, max-age=86400"})


@app.get("/api/comics/{comic_id}/page/{page_idx}")
async def api_comic_page(
    comic_id: int,
    page_idx: int,
    w: int = Query(default=0, ge=0, le=2400),
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    unlocked = _unlocked(user, x_private_token, pt)
    row = _load_comic_for_access(comic_id, unlocked)
    pages = json.loads(row["pages_json"] or "[]")
    if page_idx < 0 or page_idx >= len(pages):
        raise HTTPException(status_code=404, detail="页码超出范围")
    try:
        data, mime = await asyncio.to_thread(
            read_comic_page, row["source_type"], row["abs_path"], pages[page_idx], w
        )
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="漫画页面不存在")
    return Response(
        content=data,
        media_type=mime,
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.post("/api/comics/{comic_id}/progress")
def api_save_comic_progress(
    comic_id: int,
    body: ComicProgressBody,
    x_private_token: Optional[str] = Header(default=None),
    pt: Optional[str] = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
):
    unlocked = _unlocked(user, x_private_token, pt)
    row = _load_comic_for_access(comic_id, unlocked)
    idx = max(0, min(max(0, int(row["page_count"]) - 1), int(body.page_index)))
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO comic_progress(user_id, comic_id, page_index, updated_at)
            VALUES(?, ?, ?, ?)
            ON CONFLICT(user_id, comic_id) DO UPDATE SET page_index=excluded.page_index, updated_at=excluded.updated_at
            """,
            (user["id"], comic_id, idx, int(time.time())),
        )
    return {"ok": True, "page_index": idx}


@app.post("/api/comics/scan")
def api_scan_comics(user: dict[str, Any] = Depends(require_admin)):
    return scan_comics_library()


# ---------- Static Web Frontend ----------

if WEB_DIR.exists() and (WEB_DIR / "assets").exists():
    app.mount("/assets", StaticFiles(directory=str(WEB_DIR / "assets")), name="assets")


@app.get("/{full_path:path}")
def serve_spa(full_path: str):
    if full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="API route not found")
    if WEB_DIR.exists():
        candidate = (WEB_DIR / full_path).resolve()
        if full_path and candidate.is_file() and str(candidate).startswith(str(WEB_DIR.resolve())):
            return FileResponse(candidate)
        index_html = WEB_DIR / "index.html"
        if index_html.exists():
            return FileResponse(index_html)
    return Response("Vamos Cinema API is running. Web UI not built yet.", media_type="text/plain")
