"""Extra footage providers for the realistic director (plan.md 6.5, T-12): Pixabay and Pexels.

Pixabay (checked 2026-12-31 at pixabay.com/api/docs): GET https://pixabay.com/api/videos/?key=<PIXABAY_API_KEY>&q=...,
100 requests per 60 s per key, responses must be cached for 24 hours, no systematic mass downloads, show where media
comes from. Reply: {"hits": [{"id", "pageURL", "tags", "duration", "user", "videos": {"large"|"medium"|"small"|"tiny":
{"url", "width", "height", "size"}}}]}.
Pexels: the documentation returned HTTP 403 to our fetch, so the request shape below (GET https://api.pexels.com/videos/search,
header "Authorization: <PEXELS_API_KEY>", reply videos[].{id, url, user{name}, duration, video_files[]{link, width, height,
file_type}}) and the licence wording are UNVERIFIED. Pexels stays off unless brains.json visuals.pexels_license_verified is
true (owner checks https://www.pexels.com/license/ first).
Both providers are used only when their key exists. Every candidate carries the rights fields that I3 needs.
"""
import hashlib
import json
import pathlib
import time

from pipeline import config

CACHE_SECONDS = 24 * 3600
LICENSES = {  # explicit allowlist entries (realistic.license_ok); nothing else from these providers is accepted
    "Pixabay Content License": "https://pixabay.com/service/license-summary/",
    "Pexels License": "https://www.pexels.com/license/",
}
HOSTS = {"pixabay": ("cdn.pixabay.com",), "pexels": ("videos.pexels.com", "player.vimeo.com")}


def _cache_path(url, params):
    key = hashlib.sha256((url + json.dumps(params, sort_keys=True)).encode()).hexdigest()[:32]
    return pathlib.Path(config.OUTPUT_DIR) / "cache" / "footage" / f"{key}.json"


def cached_get(url, params, headers=None, getter=None, now=None):
    """GET JSON with a 24 h on-disk cache (Pixabay rule). getter(url, params, headers) is injectable for tests."""
    p = _cache_path(url, {k: v for k, v in params.items() if k != "key"})
    now = time.time() if now is None else now
    if p.exists() and now - p.stat().st_mtime < CACHE_SECONDS:
        return json.loads(p.read_text(encoding="utf-8"))
    if getter is None:
        import requests
        r = requests.get(url, params=params, headers=headers or {}, timeout=30)
        if r.status_code == 429:
            raise RuntimeError("provider rate limit (429)")
        r.raise_for_status()
        data = r.json()
    else:
        data = getter(url, params, headers or {})
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data), encoding="utf-8")
    return data


def pixabay_search(query, key=None, getter=None, per_page=30):
    key = key if key is not None else (config.env("PIXABAY_API_KEY") or "").strip()
    if not key:
        return []
    data = cached_get("https://pixabay.com/api/videos/", {"key": key, "q": str(query)[:100], "per_page": per_page,
                                                          "safesearch": "true"}, getter=getter)
    out = []
    for h in data.get("hits", []):
        vids = h.get("videos") or {}
        best = next((vids[k] for k in ("large", "medium") if (vids.get(k) or {}).get("url") and vids[k].get("height", 0) >= 1080), None)
        if not best:
            continue
        out.append({"page_id": f"pixabay:{h['id']}", "provider": "pixabay", "title": f"{h.get('tags', '')} (Pixabay {h['id']})"[:200],
                    "url": best["url"], "width": int(best.get("width") or 0), "height": int(best.get("height") or 0),
                    "size": int(best.get("size") or 1), "mime": "video/mp4", "creator": str(h.get("user") or "")[:160],
                    "license": "Pixabay Content License", "license_url": LICENSES["Pixabay Content License"],
                    "restrictions": "", "page_url": h.get("pageURL") or ""})
    return out


def pexels_search(query, key=None, getter=None, per_page=30, enabled=False):
    key = key if key is not None else (config.env("PEXELS_API_KEY") or "").strip()
    if not key or not enabled:
        return []
    data = cached_get("https://api.pexels.com/videos/search", {"query": str(query)[:100], "per_page": per_page, "orientation": "portrait"},
                      headers={"Authorization": key}, getter=getter)
    out = []
    for v in data.get("videos", []):
        files = [f for f in v.get("video_files", []) if f.get("file_type") == "video/mp4" and (f.get("height") or 0) >= 1080]
        if not files:
            continue
        f = sorted(files, key=lambda f: f.get("height") or 0)[0]
        out.append({"page_id": f"pexels:{v['id']}", "provider": "pexels", "title": f"{v.get('url', '').rstrip('/').rsplit('/', 1)[-1].replace('-', ' ')}"[:200],
                    "url": f["link"], "width": int(f.get("width") or 0), "height": int(f.get("height") or 0), "size": 1,
                    "mime": "video/mp4", "creator": str((v.get("user") or {}).get("name") or "")[:160],
                    "license": "Pexels License", "license_url": LICENSES["Pexels License"], "restrictions": "", "page_url": v.get("url") or ""})
    return out


# ---------------- clip history (14-day reuse rule) ----------------

HISTORY = config.ROOT / "data" / "clip_history.json"


def _history(path=None):
    p = pathlib.Path(path or HISTORY)
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except ValueError:
        return {}


def recently_used(key, days=14, path=None, today=None):
    import datetime
    today = today or datetime.date.today()
    return [d for d in _history(path).get(str(key), []) if (today - datetime.date.fromisoformat(d)).days < days]


def record_use(records, path=None, today=None):
    """Called when a job is published: one date per clip used (original motion graphics are not tracked)."""
    import datetime
    today = (today or datetime.date.today()).isoformat()
    data = _history(path)
    for r in records:
        if r.get("source") == "original_motion_graphic" or not r.get("clip_key"):
            continue
        data.setdefault(r["clip_key"], []).append(today)
        data[r["clip_key"]] = data[r["clip_key"]][-20:]
    p = pathlib.Path(path or HISTORY)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    return data
