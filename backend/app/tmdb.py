import hashlib
import logging
from pathlib import Path
from typing import Any, Optional

import httpx

from .config import COVERS_DIR

logger = logging.getLogger("vamos.cinema.tmdb")

TMDB_API_BASE = "https://api.themoviedb.org/3"
TMDB_IMG_BASE = "https://image.tmdb.org/t/p"


async def search_tmdb(api_key: str, query: str, media_type: str = "movie", year: Optional[int] = None) -> list[dict[str, Any]]:
    endpoint = "search/tv" if media_type == "series" else "search/movie"
    params: dict[str, Any] = {
        "api_key": api_key,
        "query": query,
        "language": "zh-CN",
        "include_adult": "false",
    }
    if year:
        params["first_air_date_year" if media_type == "series" else "year"] = str(year)

    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
        resp = await client.get(f"{TMDB_API_BASE}/{endpoint}", params=params)
        resp.raise_for_status()
        data = resp.json()

    results = []
    for item in (data.get("results") or [])[:10]:
        title = item.get("name") or item.get("title") or ""
        orig = item.get("original_name") or item.get("original_title") or ""
        date_str = item.get("first_air_date") or item.get("release_date") or ""
        y = int(date_str[:4]) if len(date_str) >= 4 and date_str[:4].isdigit() else None
        poster_path = item.get("poster_path") or ""
        backdrop_path = item.get("backdrop_path") or ""
        results.append(
            {
                "tmdb_id": item.get("id"),
                "title": title,
                "original_title": orig,
                "year": y,
                "overview": item.get("overview") or "",
                "rating": round(float(item.get("vote_average") or 0), 1),
                "poster_url": f"{TMDB_IMG_BASE}/w500{poster_path}" if poster_path else "",
                "backdrop_url": f"{TMDB_IMG_BASE}/w1280{backdrop_path}" if backdrop_path else "",
                "poster_path": poster_path,
                "backdrop_path": backdrop_path,
            }
        )
    return results


async def download_tmdb_image(image_path: str, size: str = "w500") -> str:
    if not image_path:
        return ""
    COVERS_DIR.mkdir(parents=True, exist_ok=True)
    url = f"{TMDB_IMG_BASE}/{size}{image_path}"
    ext = Path(image_path).suffix or ".jpg"
    fname = hashlib.md5(url.encode("utf-8")).hexdigest() + ext
    dest = COVERS_DIR / fname
    if dest.exists() and dest.stat().st_size > 500:
        return str(dest)
    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        dest.write_bytes(resp.content)
    return str(dest)
