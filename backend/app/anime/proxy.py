import asyncio
import logging
import re
from typing import Any, Optional
from urllib.parse import quote, urljoin, urlparse

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import PlainTextResponse, Response, StreamingResponse

from ..config import CLASH_PROXY_URL
from ..security import sign_proxy_payload, verify_proxy_payload
from .sniffer import ResolvedStream, get_captured_playlist

logger = logging.getLogger("vamos.anime.proxy")

_URI_ATTR_RE = re.compile(r'URI="([^"]+)"')

_clients: dict[bool, Optional[httpx.AsyncClient]] = {False: None, True: None}
_clients_lock = asyncio.Lock()


async def _get_stream_client(use_clash: bool) -> httpx.AsyncClient:
    key = bool(use_clash and CLASH_PROXY_URL)
    c = _clients.get(key)
    if c is not None and not c.is_closed:
        return c
    async with _clients_lock:
        c = _clients.get(key)
        if c is None or c.is_closed:
            c = httpx.AsyncClient(
                timeout=httpx.Timeout(connect=10.0, read=120.0, write=15.0, pool=15.0),
                limits=httpx.Limits(max_connections=40, max_keepalive_connections=16, keepalive_expiry=15.0),
                follow_redirects=True,
                verify=False,
                proxy=CLASH_PROXY_URL if key else None,
            )
            _clients[key] = c
    return c


async def _close_later(client: httpx.AsyncClient, delay: float = 30.0) -> None:
    try:
        await asyncio.sleep(delay)
        if not client.is_closed:
            await client.aclose()
    except Exception:
        pass


async def _recycle_stream_client(use_clash: bool, failed_client: httpx.AsyncClient) -> None:
    key = bool(use_clash and CLASH_PROXY_URL)
    async with _clients_lock:
        if _clients.get(key) is not failed_client:
            return
        _clients[key] = None
    if not failed_client.is_closed:
        asyncio.create_task(_close_later(failed_client))


async def close_clients() -> None:
    async with _clients_lock:
        for k in list(_clients.keys()):
            c = _clients[k]
            _clients[k] = None
            if c is not None and not c.is_closed:
                try:
                    await c.aclose()
                except Exception:
                    pass


def _sign_url(url: str, *, referer: str = "", ua: str = "", use_clash: bool = False) -> str:
    tk = sign_proxy_payload(
        {
            "u": url,
            "r": referer,
            "ua": ua,
            "c": 1 if use_clash else 0,
        },
        ttl_sec=6 * 3600,
    )
    return f"/api/anime/proxy/stream?tk={quote(tk, safe='')}"


def rewrite_m3u8_content(
    content: str,
    base_url: str,
    *,
    referer: str = "",
    ua: str = "",
    use_clash: bool = False,
) -> str:
    out_lines: list[str] = []
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped:
            out_lines.append(line)
            continue
        if stripped.startswith("#"):
            if 'URI="' in stripped:
                def _repl(m: re.Match[str]) -> str:
                    abs_u = urljoin(base_url, m.group(1).strip())
                    return f'URI="{_sign_url(abs_u, referer=referer, ua=ua, use_clash=use_clash)}"'

                out_lines.append(_URI_ATTR_RE.sub(_repl, line))
            else:
                out_lines.append(line)
            continue
        abs_seg = urljoin(base_url, stripped)
        out_lines.append(_sign_url(abs_seg, referer=referer, ua=ua, use_clash=use_clash))
    return "\n".join(out_lines) + "\n"


def build_playback_payload(
    resolved: ResolvedStream,
    *,
    use_clash: bool = False,
    force_proxy: bool = False,
) -> dict[str, Any]:
    if resolved.playlist_id:
        tk = sign_proxy_payload({"pid": resolved.playlist_id}, ttl_sec=6 * 3600)
        proxy_url = f"/api/anime/proxy/playlist/{resolved.playlist_id}.m3u8?tk={quote(tk, safe='')}"
        return {
            "mode": "proxy",
            "is_hls": True,
            "direct_url": "",
            "proxy_url": proxy_url,
            "prefer_proxy": True,
        }

    proxy_url = _sign_url(
        resolved.url,
        referer=resolved.referer,
        ua=resolved.user_agent,
        use_clash=use_clash,
    )
    is_https = resolved.url.lower().startswith("https://")
    # Prefer direct CDN playback when HTTPS, no Clash needed, not forced, and likely CORS-friendly;
    # frontend will automatically fallback to proxy_url if browser direct load fails (CORS / Referer).
    prefer_proxy = bool(force_proxy or use_clash or not is_https)
    return {
        "mode": "proxy" if prefer_proxy else "direct",
        "is_hls": resolved.is_hls,
        "direct_url": resolved.url if is_https and not force_proxy and not use_clash else "",
        "proxy_url": proxy_url,
        "prefer_proxy": prefer_proxy,
    }


def serve_captured_playlist(pid: str, tk: str) -> PlainTextResponse:
    payload = verify_proxy_payload(tk)
    if not payload or payload.get("pid") != pid:
        raise HTTPException(status_code=403, detail="播放令牌无效或已过期")
    entry = get_captured_playlist(pid)
    if not entry:
        raise HTTPException(status_code=404, detail="缓存播放列表已过期，请刷新重播")
    base_url, text, referer, ua, use_clash = entry
    rewritten = rewrite_m3u8_content(text, base_url, referer=referer, ua=ua, use_clash=use_clash)
    return PlainTextResponse(
        rewritten,
        media_type="application/vnd.apple.mpegurl",
        headers={"Cache-Control": "no-store"},
    )


async def proxy_media_stream(tk: str, request: Request) -> Response:
    payload = verify_proxy_payload(tk)
    if not payload or not payload.get("u"):
        raise HTTPException(status_code=403, detail="媒体代理令牌无效或已过期")

    target_url = str(payload["u"])
    parsed = urlparse(target_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise HTTPException(status_code=400, detail="非法目标地址")

    referer = str(payload.get("r") or "")
    ua = str(payload.get("ua") or "") or (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    is_loopback = parsed.hostname in ("127.0.0.1", "localhost", "::1")
    use_clash = bool(payload.get("c")) and not is_loopback

    req_headers: dict[str, str] = {"User-Agent": ua, "Accept": "*/*"}
    if referer:
        req_headers["Referer"] = referer
        ref_p = urlparse(referer)
        if ref_p.scheme and ref_p.netloc:
            req_headers["Origin"] = f"{ref_p.scheme}://{ref_p.netloc}"

    range_hdr = request.headers.get("range")
    if range_hdr:
        req_headers["Range"] = range_hdr

    upstream_method = "HEAD" if request.method == "HEAD" else "GET"
    resp: Optional[httpx.Response] = None
    last_exc: Optional[Exception] = None
    for attempt in range(2):
        client = await _get_stream_client(use_clash)
        try:
            req = client.build_request(upstream_method, target_url, headers=req_headers)
            resp = await client.send(req, stream=True)
            break
        except Exception as exc:
            last_exc = exc
            logger.warning(
                "Proxy stream attempt %d/2 failed (%s) host=%s clash=%s range=%s: %s",
                attempt + 1,
                type(exc).__name__,
                parsed.hostname,
                use_clash,
                range_hdr or "-",
                exc,
            )
            await _recycle_stream_client(use_clash, client)
            if attempt == 0:
                await asyncio.sleep(0.15)

    if resp is None:
        raise HTTPException(status_code=502, detail=f"上游连接失败: {type(last_exc).__name__}: {last_exc}")

    if resp.status_code == 403 and ("Referer" in req_headers or "Origin" in req_headers):
        # Some OSS/COS buckets allow empty Referer but reject third-party site Referers
        await resp.aclose()
        no_ref_headers = {k: v for k, v in req_headers.items() if k not in ("Referer", "Origin")}
        client = await _get_stream_client(use_clash)
        try:
            req2 = client.build_request(upstream_method, target_url, headers=no_ref_headers)
            resp = await client.send(req2, stream=True)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"上游连接失败: {type(exc).__name__}: {exc}")

    if resp.status_code >= 400:
        code = resp.status_code
        await resp.aclose()
        logger.warning(
            "Proxy stream upstream HTTP %d host=%s clash=%s range=%s",
            code,
            parsed.hostname,
            use_clash,
            range_hdr or "-",
        )
        raise HTTPException(status_code=502, detail=f"上游返回 HTTP {code}")

    if request.method == "HEAD":
        out_h: dict[str, str] = {"Cache-Control": "no-store"}
        for h in ("content-length", "content-range", "accept-ranges"):
            if h in resp.headers:
                out_h[h.title()] = resp.headers[h]
        mtype = resp.headers.get("content-type") or "video/mp4"
        sc = resp.status_code
        await resp.aclose()
        return Response(status_code=sc, media_type=mtype, headers=out_h)

    final_url = str(resp.url)
    ctype = (resp.headers.get("content-type") or "").lower()
    low_path = (urlparse(final_url).path or "").lower()
    is_m3u8 = low_path.endswith(".m3u8") or "mpegurl" in ctype

    if is_m3u8:
        try:
            body = await resp.aread()
        finally:
            await resp.aclose()
        text = body.decode("utf-8", errors="replace")
        if text.lstrip().startswith("#EXTM3U"):
            rewritten = rewrite_m3u8_content(text, final_url, referer=referer, ua=ua, use_clash=use_clash)
            return PlainTextResponse(
                rewritten,
                media_type="application/vnd.apple.mpegurl",
                headers={"Cache-Control": "no-store"},
            )
        return Response(content=body, media_type=ctype or "application/octet-stream")

    out_headers: dict[str, str] = {"Cache-Control": "public, max-age=300"}
    for h in ("content-length", "content-range", "accept-ranges"):
        if h in resp.headers:
            out_headers[h.title()] = resp.headers[h]

    media_type = resp.headers.get("content-type") or "video/mp2t"
    status_code = resp.status_code

    async def _iter_bytes():
        try:
            async for chunk in resp.aiter_bytes(chunk_size=256 * 1024):
                if await request.is_disconnected():
                    break
                yield chunk
        finally:
            await resp.aclose()

    return StreamingResponse(
        _iter_bytes(),
        status_code=status_code,
        media_type=media_type,
        headers=out_headers,
    )
