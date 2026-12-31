"""Small HTTP helpers for brains: identifying User-Agent, timeouts, AgentError mapping (plan.md I7).

Wikipedia shapes, checked 2026-12-31:
- GET https://en.wikipedia.org/api/rest_v1/feed/featured/YYYY/MM/DD -> {tfa, mostread{articles[]}, onthisday[], image};
  each article has title (underscores), pageid, description, extract.
- GET https://en.wikipedia.org/api/rest_v1/page/summary/<title> -> {title, pageid, description, extract,
  content_urls{desktop{page}}}.
Hacker News: GET https://hacker-news.firebaseio.com/v0/topstories.json -> [ids]; /v0/item/<id>.json -> {title, url, type}.
Wikimedia asks for an identifying User-Agent; we send the same one as realistic.py.
"""
import json
import urllib.parse

from pipeline.brains.core import AgentError

UA = {"User-Agent": "YASGU/1.0 (https://github.com/Majenayu/YASGU)"}
TIMEOUT = 20


def get_json(url, params=None, timeout=TIMEOUT, getter=None):
    """GET JSON. 429/5xx/timeouts -> transient; 404 -> fatal; other errors -> fatal."""
    if getter is not None:
        return getter(url, params)
    import requests
    try:
        r = requests.get(url, params=params, headers=UA, timeout=timeout)
    except (requests.Timeout, requests.ConnectionError) as e:
        raise AgentError("transient", f"{type(e).__name__} for {urllib.parse.urlparse(url).netloc}")
    if r.status_code in (429, 500, 502, 503, 504):
        raise AgentError("transient", f"HTTP {r.status_code}", retry_after=r.headers.get("retry-after"))
    if r.status_code >= 400:
        raise AgentError("fatal", f"HTTP {r.status_code} for {urllib.parse.urlparse(url).netloc}")
    try:
        return r.json()
    except ValueError:
        raise AgentError("invalid", "reply was not JSON")


def wiki_feed(date, getter=None, lang="en"):
    return get_json(f"https://{lang}.wikipedia.org/api/rest_v1/feed/featured/{date:%Y/%m/%d}", getter=getter)


def wiki_summary(title, getter=None, lang="en"):
    t = urllib.parse.quote(str(title).replace(" ", "_"), safe="")
    return get_json(f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{t}", getter=getter)


def wiki_intro(title, getter=None, lang="en"):
    """Plain-text lead section (several paragraphs) via the MediaWiki API: query/prop=extracts/exintro/explaintext."""
    data = get_json(f"https://{lang}.wikipedia.org/w/api.php", params={
        "action": "query", "prop": "extracts", "exintro": 1, "explaintext": 1, "redirects": 1, "format": "json",
        "formatversion": 2, "titles": str(title).replace("_", " ")}, getter=getter)
    pages = (data.get("query") or {}).get("pages") or []
    return str((pages[0] if pages else {}).get("extract") or "")


def hn_top(limit=10, getter=None):
    ids = get_json("https://hacker-news.firebaseio.com/v0/topstories.json", getter=getter)[:limit]
    out = []
    for i in ids:
        item = get_json(f"https://hacker-news.firebaseio.com/v0/item/{int(i)}.json", getter=getter) or {}
        if item.get("type") == "story" and item.get("title"):
            out.append(item)
    return out


def dumps(obj):
    return json.dumps(obj, ensure_ascii=False)
