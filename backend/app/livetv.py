import logging
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote, urljoin, urlparse

import httpx

from .config import LIVE_M3U_PATH

logger = logging.getLogger("vamos.cinema.livetv")

_ATTR_RE = re.compile(r'([a-zA-Z0-9_-]+)="([^"]*)"')


def parse_m3u_text(text: str) -> dict[str, Any]:
    """
    Parse M3U playlist into grouped channels with multiple backup stream URLs per channel.
    Tolerates minor syntax quirks such as an unclosed quote before the channel-name comma.
    """
    lines = [ln.strip() for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    epg_url = ""
    channels_by_key: dict[str, dict[str, Any]] = {}
    ordered_keys: list[str] = []
    allowed_hosts: set[str] = set()

    pending_meta: dict[str, str] | None = None

    for line in lines:
        if not line:
            continue
        if line.startswith("#EXTM3U"):
            attrs = dict(_ATTR_RE.findall(line))
            epg_url = attrs.get("x-tvg-url") or attrs.get("url-tvg") or ""
            continue
        if line.startswith("#EXTINF:"):
            # Split header attributes and display name after the last comma
            comma_idx = line.rfind(",")
            header_part = line[:comma_idx] if comma_idx != -1 else line
            disp_name = line[comma_idx + 1:].strip() if comma_idx != -1 else ""

            attrs = dict(_ATTR_RE.findall(header_part))
            # Handle unclosed group-title="央视,CCTV-1 综合 quirk
            if "group-title" not in attrs:
                m_grp = re.search(r'group-title="([^",]+)', header_part)
                if m_grp:
                    attrs["group-title"] = m_grp.group(1).strip()

            name = disp_name or attrs.get("tvg-name") or attrs.get("tvg-id") or "未命名频道"
            group = (attrs.get("group-title") or "其他").strip() or "其他"
            logo = (attrs.get("tvg-logo") or "").strip()
            tvg_id = (attrs.get("tvg-id") or name).strip()
            pending_meta = {
                "tvg_id": tvg_id,
                "name": name,
                "group": group,
                "logo": logo,
            }
            continue
        if line.startswith("#"):
            continue

        if line.startswith("http://") or line.startswith("https://"):
            parsed = urlparse(line)
            if parsed.hostname:
                allowed_hosts.add(parsed.hostname.lower())
            meta = pending_meta or {
                "tvg_id": line,
                "name": parsed.path.split("/")[-1] or "直播频道",
                "group": "其他",
                "logo": "",
            }
            pending_meta = None

            ch_key = f"{meta['group']}::{meta['name']}"
            if ch_key not in channels_by_key:
                ordered_keys.append(ch_key)
                channels_by_key[ch_key] = {
                    "id": len(ordered_keys),
                    "tvg_id": meta["tvg_id"],
                    "name": meta["name"],
                    "group": meta["group"],
                    "logo": meta["logo"],
                    "sources": [],
                }
            if line not in channels_by_key[ch_key]["sources"]:
                channels_by_key[ch_key]["sources"].append(line)

    channels = [channels_by_key[k] for k in ordered_keys]
    groups: list[str] = []
    for ch in channels:
        if ch["group"] not in groups:
            groups.append(ch["group"])

    return {
        "ready": len(channels) > 0,
        "epg_url": epg_url,
        "groups": groups,
        "channel_count": len(channels),
        "source_count": sum(len(c["sources"]) for c in channels),
        "channels": channels,
        "allowed_hosts": sorted(allowed_hosts),
    }


def load_live_channels() -> dict[str, Any]:
    if not LIVE_M3U_PATH.exists():
        return {
            "ready": False,
            "epg_url": "",
            "groups": [],
            "channel_count": 0,
            "source_count": 0,
            "channels": [],
            "allowed_hosts": [],
        }
    text = LIVE_M3U_PATH.read_text(encoding="utf-8", errors="replace")
    return parse_m3u_text(text)


def save_live_m3u(text: str) -> dict[str, Any]:
    LIVE_M3U_PATH.parent.mkdir(parents=True, exist_ok=True)
    LIVE_M3U_PATH.write_text(text, encoding="utf-8")
    return parse_m3u_text(text)


_dynamic_allowed_hosts: set[str] = set()


def register_dynamic_host(url: str) -> None:
    parsed = urlparse(url)
    if parsed.hostname:
        h = parsed.hostname.lower()
        if not (h in ("localhost", "127.0.0.1", "::1") or h.startswith("192.168.") or h.startswith("10.") or h.startswith("100.")):
            _dynamic_allowed_hosts.add(h)


def is_url_allowed_for_proxy(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    if host in ("localhost", "127.0.0.1", "::1") or host.startswith("192.168.") or host.startswith("10.") or host.startswith("100."):
        return False
    if host in _dynamic_allowed_hosts:
        return True
    data = load_live_channels()
    if host in data["allowed_hosts"]:
        return True
    for allowed in data["allowed_hosts"]:
        parts_a = allowed.split(".")
        parts_h = host.split(".")
        if len(parts_a) >= 2 and len(parts_h) >= 2 and parts_a[-2:] == parts_h[-2:]:
            return True
    return False


def rewrite_m3u8_for_proxy(content: str, final_base_url: str, proxy_prefix: str = "/api/live/proxy?url=") -> str:
    out_lines: list[str] = []
    for raw in content.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.strip()
        if not line:
            out_lines.append("")
            continue
        if line.startswith("#"):
            # Rewrite URI="..." inside EXT-X-KEY or EXT-X-MAP
            if 'URI="' in line:
                def _rep(m: re.Match[str]) -> str:
                    abs_u = urljoin(final_base_url, m.group(1))
                    return f'URI="{proxy_prefix}{quote(abs_u, safe="")}"'
                line = re.sub(r'URI="([^"]+)"', _rep, line)
            out_lines.append(line)
            continue
        abs_url = urljoin(final_base_url, line)
        out_lines.append(f"{proxy_prefix}{quote(abs_url, safe='')}")
    return "\n".join(out_lines) + "\n"


async def fetch_remote_m3u(url: str) -> str:
    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"}) as client:
        r = await client.get(url)
        r.raise_for_status()
        return r.text
