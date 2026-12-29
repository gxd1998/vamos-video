import hashlib
import json
import logging
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import httpx

from ..config import ANIME_COVERS_DIR, CLASH_PROXY_URL
from ..db import db_session

logger = logging.getLogger("vamos.anime.bangumi")

BGM_API_BASE = "https://api.bgm.tv"
BGM_HEADERS = {
    "User-Agent": "VamosCinema/2.0 (https://github.com/gxd1998/vamos-video)",
    "Accept": "application/json",
}
ALLOWED_IMAGE_HOSTS = {
    "lain.bgm.tv",
    "bgm.tv",
    "bangumi.tv",
    "chii.in",
    "wsrv.nl",
}


def _cache_get(key: str) -> Optional[Any]:
    now = int(time.time())
    with db_session() as conn:
        row = conn.execute(
            "SELECT payload_json, expires_at FROM anime_bgm_cache WHERE cache_key = ?",
            (key,),
        ).fetchone()
    if not row or int(row["expires_at"]) < now:
        return None
    try:
        return json.loads(row["payload_json"])
    except Exception:
        return None


def _cache_set(key: str, payload: Any, ttl_sec: int) -> None:
    now = int(time.time())
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO anime_bgm_cache(cache_key, payload_json, expires_at)
            VALUES(?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                payload_json = excluded.payload_json,
                expires_at = excluded.expires_at
            """,
            (key, json.dumps(payload, ensure_ascii=False), now + ttl_sec),
        )


async def _bgm_request(
    method: str,
    path: str,
    *,
    params: Optional[dict[str, Any]] = None,
    json_body: Optional[dict[str, Any]] = None,
    timeout: float = 15.0,
) -> Any:
    url = path if path.startswith("http") else f"{BGM_API_BASE}{path}"
    last_err: Optional[Exception] = None
    # Try Clash proxy first if configured, then direct fallback (fast and reliable on vamos)
    proxies = [CLASH_PROXY_URL, None] if CLASH_PROXY_URL else [None]
    for proxy in proxies:
        try:
            async with httpx.AsyncClient(
                timeout=timeout,
                headers=BGM_HEADERS,
                follow_redirects=True,
                proxy=proxy,
            ) as client:
                resp = await client.request(method, url, params=params, json=json_body)
                if resp.status_code >= 400:
                    raise RuntimeError(f"Bangumi API HTTP {resp.status_code}: {resp.text[:200]}")
                return resp.json()
        except Exception as exc:
            last_err = exc
            logger.debug("Bangumi request via proxy=%s failed: %s", proxy, exc)
    raise RuntimeError(f"Bangumi 接口请求失败: {last_err}")


def _extract_cover(images: Optional[dict[str, Any]]) -> str:
    if not isinstance(images, dict):
        return ""
    for k in ("large", "common", "medium", "grid", "small"):
        v = images.get(k)
        if v and isinstance(v, str):
            return v.replace("http://", "https://")
    return ""


def _proxy_cover_url(raw_url: str) -> str:
    if not raw_url:
        return ""
    from urllib.parse import quote
    return f"/api/anime/image?url={quote(raw_url, safe='')}"


def _normalize_subject_card(raw: dict[str, Any]) -> dict[str, Any]:
    sid = int(raw.get("id") or 0)
    name = (raw.get("name") or "").strip()
    name_cn = (raw.get("name_cn") or "").strip()
    cover_raw = _extract_cover(raw.get("images"))
    rating_obj = raw.get("rating") if isinstance(raw.get("rating"), dict) else {}
    score = rating_obj.get("score") or raw.get("score")
    if isinstance(score, (int, float)) and score <= 0:
        score = None
    rank = rating_obj.get("rank") or raw.get("rank")
    air_date = (raw.get("date") or raw.get("air_date") or "").strip()
    eps = int(raw.get("eps") or raw.get("total_episodes") or 0)
    summary = (raw.get("summary") or raw.get("short_summary") or "").strip()
    return {
        "subject_id": sid,
        "title": name_cn or name,
        "title_cn": name_cn,
        "original_title": name,
        "cover_raw": cover_raw,
        "cover_url": _proxy_cover_url(cover_raw),
        "score": round(float(score), 1) if score else None,
        "rank": int(rank) if rank else None,
        "air_date": air_date,
        "total_episodes": eps,
        "summary": summary,
    }


async def get_calendar(force_refresh: bool = False) -> list[dict[str, Any]]:
    cache_key = "bgm:calendar"
    if not force_refresh:
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached
    data = await _bgm_request("GET", "/calendar")
    days: list[dict[str, Any]] = []
    for entry in data or []:
        wd = entry.get("weekday") or {}
        items = [_normalize_subject_card(it) for it in (entry.get("items") or []) if it.get("id")]
        days.append(
            {
                "weekday": int(wd.get("id") or 0),
                "cn": wd.get("cn") or "",
                "en": wd.get("en") or "",
                "ja": wd.get("ja") or "",
                "items": items,
            }
        )
    days.sort(key=lambda d: d["weekday"])
    _cache_set(cache_key, days, ttl_sec=6 * 3600)
    return days


async def get_trending(sort: str = "heat", page: int = 1, limit: int = 24) -> dict[str, Any]:
    sort_clean = sort if sort in ("heat", "rank", "score") else "heat"
    page = max(1, page)
    limit = max(1, min(50, limit))
    offset = (page - 1) * limit
    cache_key = f"bgm:trending:{sort_clean}:{page}:{limit}"
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    body = {
        "sort": sort_clean,
        "filter": {"type": [2]},
    }
    data = await _bgm_request("POST", "/v0/search/subjects", params={"limit": limit, "offset": offset}, json_body=body)
    items = [_normalize_subject_card(it) for it in (data.get("data") or []) if it.get("id")]
    res = {
        "total": int(data.get("total") or len(items)),
        "page": page,
        "limit": limit,
        "items": items,
    }
    _cache_set(cache_key, res, ttl_sec=6 * 3600)
    return res


async def search_subjects(keyword: str, page: int = 1, limit: int = 24) -> dict[str, Any]:
    kw = (keyword or "").strip()
    if not kw:
        return {"total": 0, "page": 1, "limit": limit, "items": []}
    page = max(1, page)
    limit = max(1, min(50, limit))
    offset = (page - 1) * limit
    cache_key = f"bgm:search:{hashlib.md5(kw.encode('utf-8')).hexdigest()}:{page}:{limit}"
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    body = {
        "keyword": kw,
        "sort": "match",
        "filter": {"type": [2]},
    }
    data = await _bgm_request("POST", "/v0/search/subjects", params={"limit": limit, "offset": offset}, json_body=body)
    items = [_normalize_subject_card(it) for it in (data.get("data") or []) if it.get("id")]
    res = {
        "total": int(data.get("total") or len(items)),
        "page": page,
        "limit": limit,
        "items": items,
    }
    _cache_set(cache_key, res, ttl_sec=1800)
    return res


async def get_subject_detail(subject_id: int, force_refresh: bool = False) -> dict[str, Any]:
    cache_key = f"bgm:subject:{subject_id}"
    if not force_refresh:
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

    subj = await _bgm_request("GET", f"/v0/subjects/{subject_id}")
    card = _normalize_subject_card(subj)

    # Extract aliases from infobox for better source search matching
    aliases: list[str] = []
    for box in subj.get("infobox") or []:
        if box.get("key") in ("别名", "中文名"):
            val = box.get("value")
            if isinstance(val, str) and val.strip():
                aliases.append(val.strip())
            elif isinstance(val, list):
                for v in val:
                    if isinstance(v, dict) and v.get("v"):
                        aliases.append(str(v["v"]).strip())

    # Fetch main episodes (type=0)
    episodes: list[dict[str, Any]] = []
    offset = 0
    while True:
        ep_data = await _bgm_request(
            "GET",
            "/v0/episodes",
            params={"subject_id": subject_id, "type": 0, "limit": 100, "offset": offset},
        )
        batch = ep_data.get("data") or []
        for ep in batch:
            sort_val = ep.get("ep") or ep.get("sort") or 0
            try:
                sort_num = float(sort_val)
            except (TypeError, ValueError):
                sort_num = float(len(episodes) + 1)
            episodes.append(
                {
                    "ep_id": int(ep.get("id") or 0),
                    "sort": sort_num,
                    "ep_label": f"{int(sort_num)}" if sort_num.is_integer() else f"{sort_num:g}",
                    "name": (ep.get("name") or "").strip(),
                    "name_cn": (ep.get("name_cn") or "").strip(),
                    "airdate": (ep.get("airdate") or "").strip(),
                    "duration": (ep.get("duration") or "").strip(),
                }
            )
        total = int(ep_data.get("total") or 0)
        offset += len(batch)
        if not batch or offset >= total or offset >= 500:
            break

    episodes.sort(key=lambda e: e["sort"])
    tags = [t.get("name") for t in (subj.get("tags") or [])[:12] if isinstance(t, dict) and t.get("name")]

    result = {
        **card,
        "summary": (subj.get("summary") or card["summary"]).strip(),
        "total_episodes": int(subj.get("total_episodes") or subj.get("eps") or len(episodes)),
        "aliases": list(dict.fromkeys(aliases))[:8],
        "tags": tags,
        "episodes": episodes,
    }
    _cache_set(cache_key, result, ttl_sec=6 * 3600)
    return result


async def fetch_cached_image(raw_url: str) -> tuple[Path, str]:
    parsed = urlparse(raw_url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or host not in ALLOWED_IMAGE_HOSTS:
        raise ValueError("不支持的图片域名")

    ANIME_COVERS_DIR.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha1(raw_url.encode("utf-8")).hexdigest()
    ext = Path(parsed.path).suffix.lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
        ext = ".jpg"
    dest = ANIME_COVERS_DIR / f"{h}{ext}"
    mime_map = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".gif": "image/gif",
    }
    if dest.exists() and dest.stat().st_size > 100:
        return dest, mime_map.get(ext, "image/jpeg")

    proxies = [CLASH_PROXY_URL, None] if CLASH_PROXY_URL else [None]
    last_err: Optional[Exception] = None
    for proxy in proxies:
        try:
            async with httpx.AsyncClient(
                timeout=15.0,
                follow_redirects=True,
                headers={"User-Agent": BGM_HEADERS["User-Agent"], "Referer": "https://bgm.tv/"},
                proxy=proxy,
            ) as client:
                resp = await client.get(raw_url)
                if resp.status_code == 200 and len(resp.content) > 100:
                    dest.write_bytes(resp.content)
                    ctype = resp.headers.get("content-type", "").split(";")[0].strip() or mime_map.get(ext, "image/jpeg")
                    return dest, ctype
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"封面拉取失败: {last_err}")
