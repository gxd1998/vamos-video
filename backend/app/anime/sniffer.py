import asyncio
import hashlib
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Optional
from urllib.parse import urlparse

from ..config import CLASH_PROXY_URL

logger = logging.getLogger("vamos.anime.sniffer")

DIRECT_VIDEO_EXTS = (".m3u8", ".mp4", ".webm", ".flv", ".mkv")
AD_URL_KEYWORDS = (
    "googleads",
    "googlesyndication",
    "adtrafficquality",
    "doubleclick",
    "hm.baidu.com",
    "cnzz.com",
    "51.la",
    "clarity.ms",
    "googletagmanager",
    "prestrain.html",
)
SKIP_RESOURCE_TYPES = {"image", "font", "stylesheet", "media"}

SNIFF_CACHE_TTL = 1800  # 30 minutes
PLAYLIST_STORE_TTL = 7200  # 2 hours


@dataclass
class ResolvedStream:
    url: str
    is_hls: bool = True
    referer: str = ""
    user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    playlist_id: str = ""
    sniffed: bool = False
    created_at: float = field(default_factory=time.time)


# In-memory caches
_SNIFF_CACHE: dict[str, ResolvedStream] = {}
# playlist_id -> (expires_at, base_url, playlist_text, referer, user_agent, use_clash)
_PLAYLIST_STORE: dict[str, tuple[float, str, str, str, str, bool]] = {}


def store_captured_playlist(
    base_url: str,
    text: str,
    referer: str = "",
    user_agent: str = "",
    use_clash: bool = False,
) -> str:
    now = time.time()
    # Clean expired entries opportunistically
    expired = [k for k, v in _PLAYLIST_STORE.items() if v[0] < now]
    for k in expired:
        _PLAYLIST_STORE.pop(k, None)
    pid = hashlib.sha256(f"{base_url}|{len(text)}|{text[:200]}".encode("utf-8", errors="ignore")).hexdigest()[:24]
    _PLAYLIST_STORE[pid] = (now + PLAYLIST_STORE_TTL, base_url, text, referer, user_agent, use_clash)
    return pid


def get_captured_playlist(pid: str) -> Optional[tuple[str, str, str, str, bool]]:
    entry = _PLAYLIST_STORE.get(pid)
    if not entry:
        return None
    exp, base_url, text, referer, ua, use_clash = entry
    if exp < time.time():
        _PLAYLIST_STORE.pop(pid, None)
        return None
    return base_url, text, referer, ua, use_clash


def _is_ad_url(url: str) -> bool:
    low = url.lower()
    return any(k in low for k in AD_URL_KEYWORDS)


def _is_direct_media_url(url: str) -> tuple[bool, bool]:
    """Return (is_direct, is_hls) for URLs that don't need browser sniffing."""
    parsed = urlparse(url)
    path = (parsed.path or "").lower()
    if path.endswith(".m3u8"):
        return True, True
    if any(path.endswith(ext) for ext in (".mp4", ".webm", ".mkv", ".flv")):
        return True, False
    return False, False


class PlaywrightSniffer:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._sem = asyncio.Semaphore(2)
        self._pw: Any = None
        self._browser: Any = None

    async def _ensure_browser(self) -> Any:
        async with self._lock:
            if self._browser is not None and self._browser.is_connected():
                return self._browser
            from playwright.async_api import async_playwright

            self._pw = await async_playwright().start()
            self._browser = await self._pw.chromium.launch(
                headless=True,
                args=[
                    "--no-sandbox",
                    "--disable-setuid-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-gpu",
                    "--disable-blink-features=AutomationControlled",
                    "--autoplay-policy=no-user-gesture-required",
                ],
            )
            logger.info("Playwright headless Chromium launched for anime sniffing")
            return self._browser

    async def close(self) -> None:
        async with self._lock:
            if self._browser is not None:
                try:
                    await self._browser.close()
                except Exception:
                    pass
                self._browser = None
            if self._pw is not None:
                try:
                    await self._pw.stop()
                except Exception:
                    pass
                self._pw = None

    async def resolve(
        self,
        episode_url: str,
        *,
        use_clash: bool = False,
        timeout_sec: float = 18.0,
        bypass_cache: bool = False,
    ) -> ResolvedStream:
        url = (episode_url or "").strip()
        if not url:
            raise ValueError("剧集地址为空")

        # Fast path: already a direct m3u8 / mp4 URL
        is_direct, is_hls = _is_direct_media_url(url)
        if is_direct:
            return ResolvedStream(url=url, is_hls=is_hls, sniffed=False)

        cache_key = f"{url}|clash={int(use_clash)}"
        if not bypass_cache:
            cached = _SNIFF_CACHE.get(cache_key)
            if cached and (time.time() - cached.created_at) < SNIFF_CACHE_TTL:
                if not cached.playlist_id or get_captured_playlist(cached.playlist_id) is not None:
                    return cached

        async with self._sem:
            result = await self._sniff_with_playwright(url, use_clash=use_clash, timeout_sec=timeout_sec)
            _SNIFF_CACHE[cache_key] = result
            return result

    async def _sniff_with_playwright(
        self,
        episode_url: str,
        *,
        use_clash: bool,
        timeout_sec: float,
    ) -> ResolvedStream:
        browser = await self._ensure_browser()
        ua = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
        ctx_kwargs: dict[str, Any] = {
            "user_agent": ua,
            "viewport": {"width": 1280, "height": 720},
            "ignore_https_errors": True,
            "locale": "zh-CN",
        }
        if use_clash and CLASH_PROXY_URL:
            ctx_kwargs["proxy"] = {"server": CLASH_PROXY_URL}

        context = await browser.new_context(**ctx_kwargs)
        found_fut: asyncio.Future[ResolvedStream] = asyncio.get_running_loop().create_future()

        def _complete(stream: ResolvedStream) -> None:
            if not found_fut.done():
                found_fut.set_result(stream)

        try:
            page = await context.new_page()

            # Abort ads & font files only (keep stylesheets/scripts intact so modern players mount)
            async def _route_handler(route: Any) -> None:
                req = route.request
                r_url = req.url
                if _is_ad_url(r_url):
                    await route.abort()
                    return
                if req.resource_type == "font":
                    await route.abort()
                    return
                await route.continue_()

            await page.route("**/*", _route_handler)

            # Fast request-level detection for GET .m3u8 URLs (before waiting for full body)
            def _on_request(req: Any) -> None:
                if found_fut.done():
                    return
                r_url = req.url
                if not r_url.startswith("http") or _is_ad_url(r_url):
                    return
                low_path = (urlparse(r_url).path or "").lower()
                method = (req.method or "GET").upper()
                if method == "GET" and low_path.endswith(".m3u8"):
                    req_headers = req.headers or {}
                    referer = req_headers.get("referer") or episode_url
                    logger.info("Sniffed M3U8 request (GET): %s", r_url[:120])
                    _complete(
                        ResolvedStream(
                            url=r_url,
                            is_hls=True,
                            referer=referer,
                            user_agent=ua,
                            sniffed=True,
                        )
                    )

            page.on("request", _on_request)

            async def _on_response(resp: Any) -> None:
                if found_fut.done():
                    return
                try:
                    r_url = resp.url
                    if not r_url.startswith("http") or _is_ad_url(r_url):
                        return
                    status = resp.status
                    if status < 200 or status >= 400:
                        return
                    headers = resp.headers or {}
                    ctype = (headers.get("content-type") or "").lower()
                    req = resp.request
                    req_headers = req.headers or {}
                    referer = req_headers.get("referer") or episode_url
                    method = (req.method or "GET").upper()
                    low_path = (urlparse(r_url).path or "").lower()

                    is_m3u8_hint = (
                        low_path.endswith(".m3u8")
                        or "mpegurl" in ctype
                        or "x-mpegurl" in ctype
                        or "m3u8" in r_url.lower()
                    )

                    # Inspect text responses that might be M3U8 playlists (including Level-4 POST APIs!)
                    if is_m3u8_hint or ("text/" in ctype or "application/octet-stream" in ctype or "json" not in ctype):
                        clen = int(headers.get("content-length") or 0)
                        if is_m3u8_hint or (0 < clen < 512 * 1024 and not low_path.endswith((".js", ".css", ".html", ".svg", ".wasm"))):
                            try:
                                body_bytes = await resp.body()
                            except Exception:
                                body_bytes = b""
                            if body_bytes and body_bytes.lstrip()[:7] == b"#EXTM3U":
                                text = body_bytes.decode("utf-8", errors="replace")
                                pid = ""
                                if method != "GET":
                                    pid = store_captured_playlist(
                                        r_url, text, referer=referer, user_agent=ua, use_clash=use_clash
                                    )
                                logger.info("Sniffed M3U8 (%s): %s", method, r_url[:120])
                                _complete(
                                    ResolvedStream(
                                        url=r_url,
                                        is_hls=True,
                                        referer=referer,
                                        user_agent=ua,
                                        playlist_id=pid,
                                        sniffed=True,
                                    )
                                )
                                return

                    # Direct MP4/video stream detection
                    is_video_ctype = ctype.startswith("video/") and "mp2t" not in ctype
                    is_mp4_path = low_path.endswith((".mp4", ".webm", ".flv", ".mkv"))
                    if is_video_ctype or is_mp4_path:
                        clen = int(headers.get("content-length") or 0)
                        # Ignore tiny ad bumpers / placeholder clips (< 300KB) unless chunked
                        if clen == 0 or clen > 300_000:
                            logger.info("Sniffed direct video: %s", r_url[:120])
                            _complete(
                                ResolvedStream(
                                    url=r_url,
                                    is_hls=False,
                                    referer=referer,
                                    user_agent=ua,
                                    sniffed=True,
                                )
                            )
                            return
                except Exception as exc:
                    logger.debug("Response inspect warning: %s", exc)

            page.on("response", lambda r: asyncio.create_task(_on_response(r)))

            # Navigate without waiting for full load (streams often trigger early)
            nav_task = asyncio.create_task(
                page.goto(episode_url, wait_until="domcontentloaded", timeout=int(timeout_sec * 1000))
            )

            # Poll DOM across all frames for <video>/<source> as fallback (first check quickly at 0.25s)
            async def _poll_dom() -> None:
                delays = [0.25, 0.5] + [1.0] * int(timeout_sec)
                for delay in delays:
                    if found_fut.done():
                        return
                    await asyncio.sleep(delay)
                    if found_fut.done():
                        return
                    try:
                        for frame in page.frames:
                            src = await frame.evaluate(
                                """() => {
                                    const vids = document.querySelectorAll('video, video source');
                                    for (const el of vids) {
                                        const s = el.currentSrc || el.src || el.getAttribute('src') || '';
                                        if (s && s.startsWith('http') && !s.startsWith('blob:')) return s;
                                    }
                                    return '';
                                }"""
                            )
                            if src and not _is_ad_url(src):
                                is_hls = ".m3u8" in src.lower()
                                logger.info("Sniffed DOM video src: %s", src[:120])
                                _complete(
                                    ResolvedStream(
                                        url=src,
                                        is_hls=is_hls,
                                        referer=frame.url or episode_url,
                                        user_agent=ua,
                                        sniffed=True,
                                    )
                                )
                                return
                    except Exception:
                        pass

            poll_task = asyncio.create_task(_poll_dom())

            try:
                stream = await asyncio.wait_for(found_fut, timeout=timeout_sec)
                return stream
            except asyncio.TimeoutError:
                raise TimeoutError(f"视频流嗅探超时 ({int(timeout_sec)}s)，请尝试切换其他源或线路")
            finally:
                nav_task.cancel()
                poll_task.cancel()
                await asyncio.gather(nav_task, poll_task, return_exceptions=True)
        finally:
            try:
                await context.close()
            except Exception:
                pass


sniffer = PlaywrightSniffer()
