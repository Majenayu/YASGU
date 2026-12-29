"""Multi-source realistic stock video search.

Sources: pexels, pixabay (API keys from local .env), coverr, mixkit (public pages, no key),
local_clips (own clip folder), ai_fallback (only when a provider is configured in .env).
Keys are read from the environment only and are never logged.
"""
import html
import pathlib
import re
import urllib.parse

import requests

from pipeline import config, runlog

VIDEO_EXTS = (".mp4", ".mov", ".webm", ".m4v")
_UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
}


def _get(url, headers=None, params=None, timeout=30, retries=2):
    """GET with a short retry for flaky connections."""
    last = None
    for _ in range(retries + 1):
        try:
            return requests.get(url, headers=headers or _UA, params=params, timeout=timeout)
        except requests.RequestException as e:
            last = e
    raise last


def _item(source, **kw):
    base = {
        "source": source,
        "id": None,
        "url": None,
        "path": None,
        "width": None,
        "height": None,
        "duration": None,
        "title": "",
        "query": "",
        "watermarked": False,
        "vertical": None,
    }
    base.update(kw)
    return base


def local_clip_dirs():
    return [config.ROOT / "assets" / "clips", config.ROOT / "data" / "clips"]


def search_pexels(query, per_page=5):
    key = config.env("PEXELS_API_KEY")
    if not key:
        raise RuntimeError("PEXELS_API_KEY is not set in local .env")
    r = _get(
        "https://api.pexels.com/videos/search",
        headers={"Authorization": key},
        params={"query": query, "per_page": per_page, "orientation": "portrait"},
        timeout=30,
    )
    r.raise_for_status()
    out = []
    for v in r.json().get("videos", []):
        files = [f for f in v.get("video_files", []) if f.get("link")]
        if not files:
            continue

        def score(f):
            h = f.get("height") or 0
            w = f.get("width") or 0
            return (0 if h > w else 1, 0 if h >= 1080 else 1, abs(h - 1920))

        best = sorted(files, key=score)[0]
        w, h = best.get("width") or 0, best.get("height") or 0
        out.append(
            _item(
                "pexels",
                id=v.get("id"),
                url=best["link"],
                width=w,
                height=h,
                duration=v.get("duration"),
                title=(v.get("url") or "").rstrip("/").rsplit("/", 1)[-1].replace("-", " "),
                page_url=v.get("url"), creator=(v.get("user") or {}).get("name"),
                query=query,
                vertical=bool(h > w),
            )
        )
    return out


def search_pixabay(query, per_page=5):
    key = config.env("PIXABAY_API_KEY")
    if not key:
        raise RuntimeError("PIXABAY_API_KEY is not set in local .env")
    r = _get(
        "https://pixabay.com/api/videos/",
        params={"key": key, "q": query, "per_page": per_page, "safesearch": "true"},
        timeout=30,
    )
    r.raise_for_status()
    out = []
    for v in r.json().get("hits", []):
        videos = v.get("videos") or {}
        pick = None
        for name in ("large", "medium", "small"):
            c = videos.get(name) or {}
            if not c.get("url"):
                continue
            if pick is None or (c.get("height") or 0) > (pick.get("height") or 0):
                pick = c
        if not pick:
            continue
        w, h = pick.get("width") or 0, pick.get("height") or 0
        out.append(
            _item(
                "pixabay",
                id=v.get("id"),
                url=pick["url"],
                width=w,
                height=h,
                duration=v.get("duration"),
                title=v.get("tags", ""),
                page_url=v.get("pageURL"), creator=v.get("user"),
                query=query,
                vertical=bool(h > w),
            )
        )
    return out


def _slug(query):
    return "-".join(re.findall(r"[a-zA-Z0-9]+", query.lower()))


def search_coverr(query, per_page=5):
    """Coverr vertical (9:16) free clips. Uses the public search page with the vertical filter."""
    slug = _slug(query)
    if not slug:
        return []
    r = _get(f"https://coverr.co/s?q={urllib.parse.quote(slug)}&filters=is_vertical:true", timeout=30)
    r.raise_for_status()
    text = r.text
    out = []
    seen = set()
    for m in re.finditer(r'"urls":\{"mp4":"(https://cdn\.coverr\.co/videos/[^"]+)"', text):
        url = m.group(1)
        s = url.split("/videos/")[1].split("/")[0]
        if s in seen:
            continue
        seen.add(s)
        if "ai-generation" in s:  # skip AI generated clips: realistic real stock only
            continue
        if "premium" in s:  # skip paid/premium clips: free stock only
            continue
        win = text[max(0, m.start() - 350):m.end()]
        ars = re.findall(r'"aspectRatio":"([^"]+)"', win)
        if not ars or ars[-1] != "9:16":
            continue  # vertical Shorts clips only
        durs = re.findall(r'"duration":"([\d.]+)"', win)
        dur = float(durs[-1]) if durs else None
        out.append(
            _item(
                "coverr",
                id=s,
                url=url,
                title=s.replace("coverr-", "").replace("-", " "),
                query=query,
                width=1080,
                height=1920,
                duration=round(dur, 2) if dur else None,
                vertical=True,
            )
        )
        if len(out) >= per_page:
            break
    return out


def search_mixkit(query, per_page=5):
    """Mixkit free clips. Keeps only vertical (portrait) clips and uses the 1080p file when it exists."""
    slug = _slug(query)
    if not slug:
        return []
    r = _get(f"https://mixkit.co/free-stock-video/{urllib.parse.quote(slug)}/", timeout=30)
    if r.status_code != 200:
        return []
    out = []
    seen = set()
    pat = (
        r'<img src="https://assets\.mixkit\.co/videos/(\d+)/\1-thumb[^"]*" '
        r'class="item-grid-video-player__thumb" alt="([^"]*)" width="(\d+)" height="(\d+)"'
    )
    for m in re.finditer(pat, r.text):
        vid, title, tw, th = m.group(1), html.unescape(m.group(2)), int(m.group(3)), int(m.group(4))
        if vid in seen:
            continue
        seen.add(vid)
        if th <= tw:
            continue  # landscape clip: skip, Shorts need vertical clips
        # 720p file: about 720x1280 for vertical clips. The 1080p files are 30-100 MB and too slow to fetch.
        height = int(round(720 * th / tw / 2.0) * 2)
        out.append(
            _item(
                "mixkit",
                id=vid,
                url=f"https://assets.mixkit.co/videos/{vid}/{vid}-720.mp4",
                title=title,
                query=query,
                width=720,
                height=height,
                duration=None,
                vertical=True,
            )
        )
        if len(out) >= per_page:
            break
    return out


def search_local(query, per_page=5):
    words = set(re.findall(r"[a-z0-9]+", query.lower()))
    out = []
    for d in local_clip_dirs():
        d = pathlib.Path(d)
        if not d.is_dir():
            continue
        for p in sorted(d.rglob("*")):
            if p.suffix.lower() not in VIDEO_EXTS:
                continue
            name_words = set(re.findall(r"[a-z0-9]+", p.stem.lower()))
            if words and not (words & name_words):
                continue
            out.append(
                _item(
                    "local_clips",
                    id=p.stem,
                    path=str(p),
                    url=p.as_uri(),
                    title=p.stem.replace("_", " ").replace("-", " "),
                    query=query,
                )
            )
            if len(out) >= per_page:
                return out
    return out


def search_ai_fallback(query, per_page=5):
    """AI image-to-video fallback. Allowed only when a provider is configured in local .env."""
    if not (config.env("IMAGE_TO_VIDEO_API_URL") and config.env("IMAGE_TO_VIDEO_API_KEY")):
        raise RuntimeError("ai_fallback not configured. Set IMAGE_TO_VIDEO_API_URL and IMAGE_TO_VIDEO_API_KEY in .env.")
    raise RuntimeError("ai_fallback provider call is not implemented in Phase 1.")


def search_wikimedia(query, per_page=8):
    """Keyless Commons search, accepting verified public-domain/CC0 or CC BY with attribution."""
    term = " ".join(str(query).split())
    if not term:
        return []
    response = _get("https://commons.wikimedia.org/w/api.php",
                    headers={"User-Agent": "YASGU/1.0 (https://github.com/Majenayu/YASGU)"},
                    params={"action":"query", "format":"json", "formatversion":2,
                            "generator":"search", "gsrnamespace":6, "gsrsearch":term+" filetype:video",
                            "gsrlimit":min(50,max(20,int(per_page)*4)), "prop":"imageinfo",
                            "iiprop":"url|size|mime|extmetadata",
                            "iiextmetadatafilter":"LicenseShortName|LicenseUrl|Artist|Restrictions|Copyrighted"},
                    timeout=25, retries=1)
    response.raise_for_status()
    out=[]
    for page in response.json().get("query",{}).get("pages",[]):
        for image in page.get("imageinfo",[])[:1]:
            meta=image.get("extmetadata") or {}
            def value(key): return str((meta.get(key) or {}).get("value") or "").strip()
            license_name=value("LicenseShortName")
            creator=html.unescape(re.sub(r"<[^>]*>","",value("Artist"))).strip()[:160]
            license_url=value("LicenseUrl")
            public_domain=license_name.casefold() in ("public domain","cc0","cc0 1.0","cc-pd-mark")
            by_license=(re.fullmatch(r"CC BY (?:2\.0|2\.5|3\.0|4\.0)", license_name, re.I)
                        and creator and image.get("descriptionurl")
                        and urllib.parse.urlparse(license_url).hostname == "creativecommons.org"
                        and urllib.parse.urlparse(license_url).path.startswith("/licenses/by/"))
            if not (public_domain or by_license):
                continue
            if value("Restrictions") or not str(image.get("mime","")).startswith("video/"):
                continue
            url=image.get("url") or ""
            if urllib.parse.urlparse(url).hostname != "upload.wikimedia.org":
                continue
            w,h=int(image.get("width") or 0),int(image.get("height") or 0)
            # Prefer genuine portrait assets; a 4K landscape video can be cropped to 1080x1920.
            crop = h >= 1280 and w >= h and int(h * 9/16) >= 720
            if not (h>w and min(w,h)>=720) and not crop:
                continue
            if int(image.get("size") or 0) > 300*1024*1024:
                continue
            out.append(_item("wikimedia",id=page.get("pageid"),url=url,width=w,height=h,
                             title=page.get("title","").removeprefix("File:"),query=term,
                             vertical=h>w,safe_crop=crop,page_url=image.get("descriptionurl"),
                             creator=creator,
                             license=license_name,license_url=license_url))
    return out[:per_page]


SOURCES = {
    "wikimedia": search_wikimedia,
    "pexels": search_pexels,
    "pixabay": search_pixabay,
    "coverr": search_coverr,
    "mixkit": search_mixkit,
    "local_clips": search_local,
    "ai_fallback": search_ai_fallback,
}


def search_all(query, per_page=5, sources=None):
    """Search every configured source. Returns results plus per-source errors/notes."""
    config.ensure_env()
    cfg = config.load()
    order = list(sources) if sources else list(cfg.get("sources") or SOURCES.keys())
    if config.env("GITHUB_ACTIONS") == "true":
        order = [name for name in order if name in ("pexels", "pixabay", "wikimedia")]
    results, errors = [], []
    for name in order:
        if name == "wikimedia" and any(_score(v) is not None for v in results):
            continue
        fn = SOURCES.get(name)
        if fn is None:
            errors.append({"source": name, "error": "unknown source"})
            continue
        try:
            results += fn(query, per_page=per_page)
        except Exception as e:  # one bad source must not stop the others
            errors.append({"source": name, "error": f"{type(e).__name__}: {str(e)[:200]}"})
    runlog.log("search_stock_video", query=query, sources=order, results=len(results), errors=len(errors))
    return {"query": query, "count": len(results), "results": results, "errors": errors}


def _score(v):
    if v.get("watermarked"):
        return None
    h = v.get("height") or 0
    w = v.get("width") or 0
    known = w > 0 and h > 0
    if known:
        if h <= w and not (v.get("source") == "wikimedia" and v.get("safe_crop") and h >= 1280):
            return None  # only explicitly crop-safe high-resolution fallback footage can be landscape
        if min(w, h) < 720:
            return None  # low resolution
    vert_rank = (0 if h>w else 2) if known else 1
    res_pen = abs(h - 1920) if known else 500
    return (vert_rank, res_pen)


def pick_best(results, exclude=None, min_duration=3.0):
    """Pick the best vertical HD clip. Unknown-size clips are used only after verified ones."""
    exclude = set(exclude or [])
    scored = []
    for i, v in enumerate(results):
        if not (v.get("url") or v.get("path")):
            continue
        if v.get("url") in exclude or v.get("path") in exclude:
            continue
        if v.get("duration") and float(v["duration"]) < min_duration:
            continue
        s = _score(v)
        if s is None:
            continue
        scored.append((s, i, v))
    scored.sort(key=lambda x: (x[0], x[1]))
    return scored[0][2] if scored else None


def _download_once(url, out, timeout, max_bytes):
    tmp = out.with_suffix(out.suffix + ".part")
    size = 0
    try:
        with requests.get(url, headers=_UA, stream=True, timeout=timeout) as r:
            r.raise_for_status()
            ctype = r.headers.get("content-type", "")
            if "text/html" in ctype:
                raise RuntimeError("URL did not return a video file")
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(1024 * 256):
                    if not chunk:
                        continue
                    size += len(chunk)
                    if size > max_bytes:
                        raise RuntimeError("Video file is too large")
                    f.write(chunk)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    tmp.replace(out)
    return str(out)


def download(url, out_path, timeout=120, max_bytes=300 * 1024 * 1024, retries=2):
    """Download one clip to disk. Retries on network errors. Returns the local path."""
    out = pathlib.Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    last = None
    for _ in range(retries + 1):
        try:
            return _download_once(url, out, timeout, max_bytes)
        except requests.HTTPError as e:
            if e.response is not None and 400 <= e.response.status_code < 500:
                raise  # Never hammer a rate-limited or blocked source.
            last = e
        except (requests.RequestException, OSError) as e:
            last = e
    raise last
