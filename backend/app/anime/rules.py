import asyncio
import difflib
import json
import logging
import re
import time
from typing import Any, Optional
from urllib.parse import quote, quote_plus, urlencode, urljoin

import httpx
from jsonpath_ng import parse as jsonpath_parse
from lxml import html as lxml_html

from ..config import CLASH_PROXY_URL
from ..db import db_session

logger = logging.getLogger("vamos.anime.rules")

OFFICIAL_PLUGINS_BASE = "https://raw.githubusercontent.com/openAnimeFlow/animeFlow-assets/main/plugins"
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# High-reliability default enabled sources (mostly API / captcha-free)
DEFAULT_ENABLED_PRIORITY: dict[str, int] = {
    "girigiri": 10,
    "lzizy": 15,
    "cyc": 20,
    "xfdmnext": 25,
    "milimili": 30,
    "neosek": 35,
    "7sefun": 40,
    "age": 45,
    "mxdm": 50,
}
DEFAULT_CLASH_KEYS = {"neosek", "xfdmnext"}
DEFAULT_FORCE_PROXY_KEYS = {"neosek"}

# Built-in fallback rule for xfdmnext (bundled inside AnimeFlow desktop app)
BUILTIN_EXTRA_RULES: dict[str, dict[str, Any]] = {
    "xfdmnext": {
        "api": "2",
        "version": "1.1",
        "name": "稀饭动漫 (xfdmnext)",
        "iconUrl": "https://next.xifanacg.com/favicon.ico",
        "baseUrl": "https://next.xifanacg.com",
        "searchUrl": "",
        "searchList": "",
        "searchName": "",
        "searchLink": "",
        "lineNames": "",
        "lineList": "",
        "episode": "",
        "searchMode": "api",
        "chapterMode": "api",
        "searchApiConfig": {
            "request": {
                "method": "POST",
                "url": "https://api.xifanacg.com/rest/v1/rpc/search_animes",
                "headers": {
                    "apikey": "sb_publishable_OBIVAWACIX6lPXrO98_z24_HcsmalkA",
                    "Authorization": "Bearer sb_publishable_OBIVAWACIX6lPXrO98_z24_HcsmalkA",
                },
                "bodyType": "json",
                "body": {
                    "search_term": "{keyword}",
                    "page_number": 1,
                    "items_per_page": 24,
                },
            },
            "listPath": "$[*]",
            "namePath": "$.title",
            "sourcePath": "$.id",
        },
        "chapterApiConfig": {
            "request": {
                "method": "POST",
                "url": "https://api.xifanacg.com/rest/v1/rpc/get_anime_detail",
                "headers": {
                    "apikey": "sb_publishable_OBIVAWACIX6lPXrO98_z24_HcsmalkA",
                    "Authorization": "Bearer sb_publishable_OBIVAWACIX6lPXrO98_z24_HcsmalkA",
                },
                "bodyType": "json",
                "body": {"p_id": "{source}"},
            },
            "format": "nested",
            "roadsPath": "$.sources[*]",
            "roadNamePath": "$.name",
            "episodesPath": "$.episodes[*]",
            "episodeNamePath": "$.title",
            "episodeUrlPath": "$.id",
            "episodePage": {
                "url": "https://next.xifanacg.com/anime/{source}/play/{episodeUrl}",
                "query": {},
            },
        },
    }
}


_AT_VAR_RE = re.compile(r"(?<![A-Za-z0-9_])@([A-Za-z_][A-Za-z0-9_]*)")
_BRACE_VAR_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_EXACT_VAR_RE = re.compile(r"^(?:@([A-Za-z_][A-Za-z0-9_]*)|\{([A-Za-z_][A-Za-z0-9_]*)\})$")


def _render_template(text: str, variables: dict[str, Any], encode: bool = False) -> str:
    """Render both AnimeFlow template syntaxes: @name and {name}."""
    if not text:
        return ""

    def _sub(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in variables:
            return match.group(0)
        val = "" if variables[name] is None else str(variables[name])
        return quote(val, safe="") if encode else val

    out = _AT_VAR_RE.sub(_sub, str(text))
    return _BRACE_VAR_RE.sub(_sub, out)


def _render_value(obj: Any, variables: dict[str, Any]) -> Any:
    if isinstance(obj, str):
        trimmed = obj.strip()
        m = _EXACT_VAR_RE.match(trimmed)
        if m:
            name = m.group(1) or m.group(2)
            if name in variables:
                return variables[name]
        return _render_template(obj, variables, encode=False)
    if isinstance(obj, list):
        return [_render_value(x, variables) for x in obj]
    if isinstance(obj, dict):
        return {_render_template(str(k), variables, encode=False): _render_value(v, variables) for k, v in obj.items()}
    return obj


def _jp_find(data: Any, expr: str) -> list[Any]:
    expr = (expr or "").strip()
    if not expr:
        return []
    try:
        parsed = jsonpath_parse(expr)
        return [m.value for m in parsed.find(data)]
    except Exception as exc:
        logger.debug("JSONPath '%s' error: %s", expr, exc)
        return []


def _jp_first(data: Any, expr: str) -> str:
    vals = _jp_find(data, expr)
    if not vals or vals[0] is None:
        return ""
    return str(vals[0]).strip()


def _rel_xpath(expr: str) -> str:
    """Convert AnimeFlow Dart xpath_selector sub-expressions to lxml relative XPath."""
    e = (expr or "").strip()
    if not e:
        return ""
    # Normalize spaces around slashes that some rules have (e.g. "//div /a /text()")
    e = re.sub(r"\s+/", "/", e)
    if e.startswith("//"):
        return "." + e
    if e.startswith("/"):
        return "." + e
    return e


def _clean_xpath_root(expr: str) -> str:
    e = (expr or "").strip()
    return re.sub(r"\s+/", "/", e)


def _node_text(nodes: list[Any]) -> str:
    if not nodes:
        return ""
    first = nodes[0]
    if isinstance(first, str):
        return first.strip()
    if hasattr(first, "text_content"):
        return first.text_content().strip()
    return str(first).strip()


def _node_href(nodes: list[Any]) -> str:
    if not nodes:
        return ""
    first = nodes[0]
    if isinstance(first, str):
        return first.strip()
    if hasattr(first, "attrib"):
        return (first.attrib.get("href") or "").strip()
    return ""


async def _http_fetch(
    method: str,
    url: str,
    *,
    headers: Optional[dict[str, str]] = None,
    query: Optional[dict[str, Any]] = None,
    body_type: str = "none",
    body: Any = None,
    use_clash: bool = False,
    timeout: float = 25.0,
) -> str:
    req_headers = {"User-Agent": DEFAULT_UA, "Accept": "*/*"}
    if headers:
        req_headers.update({k: str(v) for k, v in headers.items() if v is not None})
    # Never route localhost/loopback through Clash proxy even if use_clash is accidentally checked
    is_loopback = url.startswith(("http://127.0.0.1", "http://localhost", "http://[::1]"))
    proxy = CLASH_PROXY_URL if (use_clash and CLASH_PROXY_URL and not is_loopback) else None
    kwargs: dict[str, Any] = {"params": query or None}
    if method.upper() == "POST":
        if body_type == "json":
            kwargs["json"] = body
        elif body_type in ("form", "urlencoded"):
            kwargs["data"] = body
        elif body is not None:
            kwargs["content"] = body if isinstance(body, (str, bytes)) else json.dumps(body)

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(connect=4.5, read=timeout, write=10.0, pool=5.0),
        follow_redirects=True,
        verify=False,
        headers=req_headers,
        proxy=proxy,
    ) as client:
        resp = await client.request(method.upper(), url, **kwargs)
        resp.raise_for_status()
        return resp.text


# ---------- Source CRUD & Sync ----------

def serialize_source(row: Any) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "source_key": row["source_key"],
        "name": row["name"],
        "icon_url": row["icon_url"],
        "api_level": int(row["api_level"] or 1),
        "version": row["version"],
        "enabled": bool(row["enabled"]),
        "priority": int(row["priority"] or 100),
        "use_clash": bool(row["use_clash"]),
        "force_proxy": bool(row["force_proxy"]),
        "is_private": bool(row["is_private"]) if "is_private" in row.keys() else False,
        "updated_at": int(row["updated_at"] or 0),
    }


def list_sources(only_enabled: bool = False, include_private: bool = False) -> list[dict[str, Any]]:
    with db_session() as conn:
        where = []
        if only_enabled:
            where.append("enabled = 1")
        if not include_private:
            where.append("is_private = 0")
        sql = "SELECT * FROM anime_sources"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY enabled DESC, priority ASC, id ASC"
        rows = conn.execute(sql).fetchall()
    return [serialize_source(r) for r in rows]


def get_source_row(source_key: str) -> Optional[Any]:
    with db_session() as conn:
        return conn.execute("SELECT * FROM anime_sources WHERE source_key = ?", (source_key,)).fetchone()


def upsert_source_rule(
    source_key: str,
    rule: dict[str, Any],
    *,
    force_enabled: Optional[bool] = None,
    use_clash: Optional[bool] = None,
    force_proxy: Optional[bool] = None,
    is_private: Optional[bool] = None,
) -> dict[str, Any]:
    skey = re.sub(r"[^a-zA-Z0-9_-]", "", source_key.strip().lower())
    if not skey:
        raise ValueError("无效的规则标识")
    name = (rule.get("name") or skey).strip()
    icon_url = (rule.get("iconUrl") or rule.get("icon") or "").strip()
    try:
        api_level = int(str(rule.get("api") or "1").strip())
    except ValueError:
        api_level = 1
    version = str(rule.get("version") or "1.0.0").strip()
    now = int(time.time())
    rule_str = json.dumps(rule, ensure_ascii=False)

    with db_session() as conn:
        existing = conn.execute("SELECT * FROM anime_sources WHERE source_key = ?", (skey,)).fetchone()
        if existing:
            en = existing["enabled"] if force_enabled is None else int(force_enabled)
            uc = existing["use_clash"] if use_clash is None else int(use_clash)
            fp = existing["force_proxy"] if force_proxy is None else int(force_proxy)
            priv = existing["is_private"] if is_private is None else int(is_private)
            conn.execute(
                """
                UPDATE anime_sources
                SET name=?, icon_url=?, api_level=?, version=?, rule_json=?,
                    enabled=?, use_clash=?, force_proxy=?, is_private=?, updated_at=?
                WHERE source_key=?
                """,
                (name, icon_url, api_level, version, rule_str, en, uc, fp, priv, now, skey),
            )
        else:
            default_en = int(skey in DEFAULT_ENABLED_PRIORITY) if force_enabled is None else int(force_enabled)
            default_prio = DEFAULT_ENABLED_PRIORITY.get(skey, 100)
            default_clash = int(skey in DEFAULT_CLASH_KEYS or "梯子" in name) if use_clash is None else int(use_clash)
            default_proxy = int(skey in DEFAULT_FORCE_PROXY_KEYS or default_clash == 1) if force_proxy is None else int(force_proxy)
            default_priv = int(is_private) if is_private is not None else 0
            conn.execute(
                """
                INSERT INTO anime_sources(
                    source_key, name, icon_url, api_level, version, rule_json,
                    enabled, priority, use_clash, force_proxy, is_private, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    skey, name, icon_url, api_level, version, rule_str,
                    default_en, default_prio, default_clash, default_proxy, default_priv, now,
                ),
            )
        row = conn.execute("SELECT * FROM anime_sources WHERE source_key = ?", (skey,)).fetchone()
    return serialize_source(row)


async def sync_official_rules() -> dict[str, Any]:
    """Fetch openAnimeFlow/animeFlow-assets plugins/index.json and all plugin rules."""
    proxies = [CLASH_PROXY_URL, None] if CLASH_PROXY_URL else [None]
    index_data: Optional[list[dict[str, Any]]] = None
    used_proxy: Optional[str] = None
    last_err: Optional[Exception] = None

    for proxy in proxies:
        try:
            async with httpx.AsyncClient(timeout=20.0, follow_redirects=True, proxy=proxy) as client:
                r = await client.get(f"{OFFICIAL_PLUGINS_BASE}/index.json")
                r.raise_for_status()
                index_data = r.json()
                used_proxy = proxy
                break
        except Exception as exc:
            last_err = exc

    if not isinstance(index_data, list):
        raise RuntimeError(f"同步官方规则索引失败: {last_err}")

    synced = 0
    failed: list[str] = []

    sem = asyncio.Semaphore(4)
    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True, proxy=used_proxy) as client:
        async def _fetch_one(item: dict[str, Any]) -> None:
            nonlocal synced
            path = (item.get("path") or "").strip()
            if not path:
                return
            skey = path.rsplit(".", 1)[0]
            async with sem:
                last_e: Optional[Exception] = None
                for attempt in range(2):
                    try:
                        resp = await client.get(f"{OFFICIAL_PLUGINS_BASE}/{path}")
                        resp.raise_for_status()
                        rule_obj = resp.json()
                        if not rule_obj.get("iconUrl") and item.get("icon"):
                            rule_obj["iconUrl"] = item["icon"]
                        upsert_source_rule(skey, rule_obj)
                        synced += 1
                        return
                    except Exception as exc:
                        last_e = exc
                        await asyncio.sleep(0.5)
                logger.warning("Sync rule %s failed: %s", path, last_e)
                failed.append(skey)

        await asyncio.gather(*[_fetch_one(it) for it in index_data])

    # Also ensure built-in extra rules (like xfdmnext) exist
    for skey, rule_obj in BUILTIN_EXTRA_RULES.items():
        if not get_source_row(skey):
            upsert_source_rule(skey, rule_obj)
            synced += 1

    return {"synced": synced, "failed": failed, "total": len(list_sources())}


# ---------- Rule Execution (Search & Chapters) ----------

async def search_source(source_row: Any, keyword: str) -> list[dict[str, Any]]:
    rule = json.loads(source_row["rule_json"])
    use_clash = bool(source_row["use_clash"])
    kw = (keyword or "").strip()
    if not kw:
        return []

    uses_api = (rule.get("searchMode") or "").lower() == "api"
    results: list[dict[str, Any]] = []

    if uses_api:
        cfg = rule.get("searchApiConfig") or {}
        req = cfg.get("request") or {}
        method = (req.get("method") or "GET").upper()
        url = _render_template(req.get("url") or "", {"keyword": kw}, encode=True)
        headers = _render_value(req.get("headers") or {}, {"keyword": kw})
        query = _render_value(req.get("query") or {}, {"keyword": kw})
        body_type = (req.get("bodyType") or "none").lower()
        body = _render_value(req.get("body"), {"keyword": kw}) if method == "POST" and body_type != "none" else None

        raw = await _http_fetch(
            method, url, headers=headers, query=query, body_type=body_type, body=body, use_clash=use_clash
        )
        data = json.loads(raw)
        items = _jp_find(data, cfg.get("listPath") or "$[*]")
        name_path = cfg.get("namePath") or ""
        source_path = cfg.get("sourcePath") or ""
        source_tpl = (cfg.get("sourceTemplate") or "").strip()

        for item in items:
            title = _jp_first(item, name_path)
            src_val = _jp_first(item, source_path)
            if not title or not src_val:
                continue
            if source_tpl:
                src_val = _render_template(source_tpl, {"source": src_val}, encode=True)
            results.append({"name": title, "source": src_val})
    else:
        search_url_tpl = (rule.get("searchUrl") or "").strip()
        if not search_url_tpl:
            return []
        url = search_url_tpl.replace("{keyword}", quote_plus(kw))
        raw = await _http_fetch("GET", url, use_clash=use_clash)
        doc = lxml_html.fromstring(raw)
        list_xp = _clean_xpath_root(rule.get("searchList") or "")
        name_xp = _rel_xpath(rule.get("searchName") or "")
        link_xp = _rel_xpath(rule.get("searchLink") or "")
        if not list_xp:
            return []
        nodes = doc.xpath(list_xp)
        base_url = (rule.get("baseUrl") or url).strip()
        for node in nodes:
            title = _node_text(node.xpath(name_xp)) if name_xp else ""
            href = _node_href(node.xpath(link_xp)) if link_xp else ""
            if not title or not href:
                continue
            full_src = urljoin(base_url, href)
            results.append({"name": title, "source": full_src})

    return results[:30]


async def fetch_chapters(source_row: Any, source_val: str) -> list[dict[str, Any]]:
    rule = json.loads(source_row["rule_json"])
    use_clash = bool(source_row["use_clash"])
    base_url = (rule.get("baseUrl") or "").strip()
    uses_api = (rule.get("chapterMode") or "").lower() == "api"
    roads: list[dict[str, Any]] = []

    if uses_api:
        cfg = rule.get("chapterApiConfig") or {}
        req = cfg.get("request") or {}
        method = (req.get("method") or "GET").upper()
        url = _render_template(req.get("url") or "", {"source": source_val}, encode=True)
        headers = _render_value(req.get("headers") or {}, {"source": source_val})
        query = _render_value(req.get("query") or {}, {"source": source_val})
        body_type = (req.get("bodyType") or "none").lower()
        body = _render_value(req.get("body"), {"source": source_val}) if method == "POST" and body_type != "none" else None

        raw = await _http_fetch(
            method, url, headers=headers, query=query, body_type=body_type, body=body, use_clash=use_clash
        )
        data = json.loads(raw)
        fmt = (cfg.get("format") or "delimited").lower()
        ep_page = cfg.get("episodePage") or {}

        def _build_ep_url(raw_ep_url: str) -> str:
            if ep_page and ep_page.get("url"):
                vars_map = {"source": source_val, "episodeUrl": raw_ep_url}
                built = _render_template(ep_page["url"], vars_map, encode=True)
                q_map = _render_value(ep_page.get("query") or {}, vars_map)
                if q_map:
                    sep = "&" if "?" in built else "?"
                    built = f"{built}{sep}{urlencode(q_map)}"
                return built
            if raw_ep_url.startswith("http://") or raw_ep_url.startswith("https://"):
                return raw_ep_url
            return urljoin(base_url, raw_ep_url) if base_url else raw_ep_url

        if fmt == "delimited":
            names_raw = _jp_first(data, cfg.get("roadNamesPath") or "")
            eps_raw = _jp_first(data, cfg.get("roadEpisodesPath") or "")
            road_sep = cfg.get("roadSeparator") or "$$$"
            ep_sep = cfg.get("episodeSeparator") or "#"
            field_sep = cfg.get("fieldSeparator") or "$"
            road_names = names_raw.split(road_sep) if names_raw else []
            road_blocks = eps_raw.split(road_sep) if eps_raw else []
            for idx, block in enumerate(road_blocks):
                rname = (road_names[idx] if idx < len(road_names) else f"线路 {idx + 1}").strip() or f"线路 {idx + 1}"
                ep_list = []
                for entry in block.split(ep_sep):
                    entry = entry.strip()
                    if not entry:
                        continue
                    if field_sep in entry:
                        ename, eurl = entry.split(field_sep, 1)
                    else:
                        ename, eurl = f"第{len(ep_list) + 1}集", entry
                    eurl = eurl.strip()
                    if not eurl:
                        continue
                    ep_list.append({"name": ename.strip(), "url": _build_ep_url(eurl)})
                if ep_list:
                    roads.append({"name": rname, "episodes": ep_list})
        else:
            roads_path = (cfg.get("roadsPath") or "").strip()
            road_name_path = (cfg.get("roadNamePath") or "").strip()
            eps_path = (cfg.get("episodesPath") or "").strip()
            ep_name_path = (cfg.get("episodeNamePath") or "").strip()
            ep_url_path = (cfg.get("episodeUrlPath") or "").strip()

            road_nodes = _jp_find(data, roads_path) if roads_path else [data]
            for idx, rnode in enumerate(road_nodes):
                rname = (_jp_first(rnode, road_name_path) if road_name_path else "") or f"线路 {idx + 1}"
                ep_nodes = _jp_find(rnode, eps_path) if eps_path else []
                ep_list = []
                for enode in ep_nodes:
                    ename = _jp_first(enode, ep_name_path) or f"第{len(ep_list) + 1}集"
                    eurl = _jp_first(enode, ep_url_path)
                    if not eurl:
                        continue
                    ep_list.append({"name": ename, "url": _build_ep_url(eurl)})
                if ep_list:
                    roads.append({"name": rname, "episodes": ep_list})
    else:
        url = source_val if source_val.startswith("http") else urljoin(base_url, source_val)
        raw = await _http_fetch("GET", url, use_clash=use_clash)
        doc = lxml_html.fromstring(raw)
        line_names_xp = _clean_xpath_root(rule.get("lineNames") or "")
        line_list_xp = _clean_xpath_root(rule.get("lineList") or "")
        ep_xp = _rel_xpath(rule.get("episode") or "")

        name_nodes = doc.xpath(line_names_xp) if line_names_xp else []
        list_nodes = doc.xpath(line_list_xp) if line_list_xp else []

        for idx, lnode in enumerate(list_nodes):
            rname = _node_text([name_nodes[idx]]) if idx < len(name_nodes) else f"线路 {idx + 1}"
            ep_nodes = lnode.xpath(ep_xp) if ep_xp else []
            ep_list = []
            for enode in ep_nodes:
                ename = _node_text([enode]) or f"第{len(ep_list) + 1}集"
                href = _node_href([enode])
                if not href:
                    continue
                ep_list.append({"name": ename, "url": urljoin(base_url or url, href)})
            if ep_list:
                roads.append({"name": rname or f"线路 {idx + 1}", "episodes": ep_list})

    return roads


# ---------- Title & Episode Matching ----------

def _norm_title(s: str) -> str:
    s = (s or "").lower()
    s = re.sub(r"[\s\-_·:：!！?？,，.。/\\()（）【】\[\]「」『』~～]+", "", s)
    return s


def score_title_match(target_titles: list[str], candidate: str) -> float:
    cn = _norm_title(candidate)
    if not cn:
        return 0.0
    best = 0.0
    for t in target_titles:
        tn = _norm_title(t)
        if not tn:
            continue
        if tn == cn:
            return 1.0
        if tn in cn or cn in tn:
            ratio = min(len(tn), len(cn)) / max(len(tn), len(cn))
            best = max(best, 0.72 + 0.25 * ratio)
        best = max(best, difflib.SequenceMatcher(None, tn, cn).ratio())
    return round(best, 4)


def pick_best_search_match(target_titles: list[str], results: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    if not results:
        return None
    scored = [(score_title_match(target_titles, r["name"]), i, r) for i, r in enumerate(results)]
    scored.sort(key=lambda x: (-x[0], x[1]))
    top_score, _, top_item = scored[0]
    if top_score < 0.35:
        return None
    return {**top_item, "score": top_score}


def extract_episode_number(name: str) -> Optional[float]:
    s = (name or "").strip()
    if not s:
        return None
    # Match "第12集", "第01话", "EP12", "E01", "12.5", or standalone number
    m = re.search(r"(?:第\s*|ep\s*|e\s*)(\d+(?:\.\d+)?)", s, re.IGNORECASE)
    if m:
        return float(m.group(1))
    m2 = re.search(r"(\d+(?:\.\d+)?)", s)
    if m2:
        return float(m2.group(1))
    return None


def match_episode_in_road(episodes: list[dict[str, Any]], target_ep_sort: float) -> Optional[dict[str, Any]]:
    if not episodes:
        return None
    for ep in episodes:
        num = extract_episode_number(ep.get("name") or "")
        if num is not None and abs(num - target_ep_sort) < 0.01:
            return ep
    # Fallback: 1-based positional index if integer
    idx = int(round(target_ep_sort)) - 1
    if 0 <= idx < len(episodes):
        return episodes[idx]
    return None
