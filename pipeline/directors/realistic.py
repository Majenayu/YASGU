"""Realistic footage director: rights-cleared real clips cut to the shared storyboard.

Footage comes from Wikimedia Commons (no API key). Only CC0, public domain and CC BY files are
accepted; share-alike, no-derivatives and restricted files are rejected. Every chosen clip gets a
source record. A clip is used at most once per job (page id, URL and file hash). When a scene has no
acceptable clip the render stops with MissingFootageError. It never substitutes unrelated media.

Selection follows the MoneyPrinterTurbo idea: query per scene, filter by size and orientation, rank,
download, and cut to the narration length.
"""
import html
import json
import pathlib
import re
import time
import urllib.parse

import requests

from pipeline import config, render, runlog
from pipeline.directors import storyboard as sb_mod
from pipeline.directors import timeline

NAME = "realistic_footage"
API = "https://commons.wikimedia.org/w/api.php"
UA = {"User-Agent": "YASGU/1.0 (https://github.com/Majenayu/YASGU)"}
PUBLIC_DOMAIN = ("public domain", "cc0", "cc0 1.0", "cc-pd-mark")
BY_RE = re.compile(r"CC BY (?:2\.0|2\.5|3\.0|4\.0)", re.I)
MAX_BYTES = 150 * 1024 * 1024
MIN_HEIGHT = 1080
MIN_CLIP_SECONDS = 3.0


class MissingFootageError(RuntimeError):
    def __init__(self, missing):
        self.missing = missing
        detail = "; ".join(f"{m['scene']}: queries {m['queries']}" for m in missing)
        super().__init__(f"No rights-cleared footage found for scene(s): {detail}")


def license_ok(name, creator, license_url, page_url):
    """True for public domain / CC0 or CC BY with creator, page and a creativecommons.org licence URL."""
    n = (name or "").strip()
    if n.casefold() in PUBLIC_DOMAIN:
        return True
    if BY_RE.fullmatch(n) and creator and page_url:
        u = urllib.parse.urlparse(license_url or "")
        return u.hostname == "creativecommons.org" and u.path.startswith("/licenses/by/")
    return False


def search_commons(query, limit=40, retries=4):
    for attempt in range(retries + 1):
        r = _api_get(query, limit)
        if r.status_code == 200 and "json" in r.headers.get("content-type", ""):
            break
        if attempt == retries:
            r.raise_for_status()
            raise RuntimeError("Commons returned a non-JSON reply")
        time.sleep(3 * (attempt + 1))
    return _parse(r)


def _api_get(query, limit):
    return requests.get(API, headers=UA, timeout=30, params={
        "action": "query", "format": "json", "formatversion": 2, "generator": "search", "gsrnamespace": 6,
        "gsrsearch": f"{query} filetype:video", "gsrlimit": limit, "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata",
        "iiextmetadatafilter": "LicenseShortName|LicenseUrl|Artist|Restrictions"})


def _parse(r):
    out = []
    for page in r.json().get("query", {}).get("pages", []):
        info = (page.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata") or {}

        def val(k):
            return str((meta.get(k) or {}).get("value") or "").strip()
        creator = html.unescape(re.sub(r"<[^>]*>", "", val("Artist"))).strip()[:160]
        url = info.get("url") or ""
        out.append({"page_id": page.get("pageid"), "title": page.get("title", "").removeprefix("File:"),
                    "url": url, "width": int(info.get("width") or 0), "height": int(info.get("height") or 0),
                    "size": int(info.get("size") or 0), "mime": info.get("mime", ""), "creator": creator,
                    "license": val("LicenseShortName"), "license_url": val("LicenseUrl"),
                    "restrictions": val("Restrictions"), "page_url": info.get("descriptionurl")})
    return out


def usable(c):
    return (str(c.get("mime", "")).startswith("video/") and not c.get("restrictions")
            and urllib.parse.urlparse(c.get("url", "")).hostname == "upload.wikimedia.org"
            and c.get("height", 0) >= MIN_HEIGHT and 0 < c.get("size", 0) <= MAX_BYTES
            and license_ok(c.get("license"), c.get("creator"), c.get("license_url"), c.get("page_url")))


def keyword_hits(c, keywords):
    title = c.get("title", "").casefold()
    return sum(1 for k in keywords if k.casefold() in title)


def rank(c, hits):
    portrait = c["height"] > c["width"]
    return (-hits, 0 if portrait or c["height"] >= 2160 else 1, c["size"])


def pick(candidates, keywords, used_ids, used_urls, exclude=()):
    """Best unused, licensed candidate whose title matches at least one scene keyword."""
    pool = []
    for c in candidates:
        if not usable(c) or c["page_id"] in used_ids or c["url"] in used_urls:
            continue
        if any(re.search(rf"\b{re.escape(x)}\b", c.get("title", ""), re.I) for x in exclude):
            continue
        hits = keyword_hits(c, keywords)
        if hits:
            pool.append((rank(c, hits), c, hits))
    pool.sort(key=lambda x: (x[0], x[1]["title"]))
    return (pool[0][1], pool[0][2]) if pool else (None, 0)


def download(url, dest):
    dest = pathlib.Path(dest)
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    size = 0
    with requests.get(url, headers=UA, stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(1 << 18):
                size += len(chunk)
                if size > MAX_BYTES:
                    tmp.unlink(missing_ok=True)
                    raise RuntimeError("Footage file is too large")
                f.write(chunk)
    tmp.replace(dest)
    return dest


def select_footage(sb, cache_dir, search=search_commons, fetch=download):
    """Pick one clip per scene. Returns a list of selections or raises MissingFootageError."""
    cache_dir = pathlib.Path(cache_dir)
    used_ids, used_urls, used_hashes = set(), set(), set()
    chosen, missing = [], []
    for scene in sb["scenes"]:
        plan = scene["footage"]
        candidates, seen = [], set()
        for q in plan["queries"]:
            try:
                found = search(q)
            except Exception as e:  # one failed query must not hide the others
                runlog.log("footage_search_failed", scene=scene["id"], query=q, error=f"{type(e).__name__}: {str(e)[:120]}")
                continue
            for c in found:
                if c["page_id"] not in seen:
                    seen.add(c["page_id"])
                    candidates.append({**c, "query": q})
        picked = None
        while True:
            c, hits = pick(candidates, plan["keywords"], used_ids, used_urls, plan.get("exclude", ()))
            if c is None:
                break
            path = fetch(c["url"], cache_dir / f"{c['page_id']}{pathlib.Path(urllib.parse.urlparse(c['url']).path).suffix or '.webm'}")
            digest = sb_mod.sha256_file(path)
            used_ids.add(c["page_id"]); used_urls.add(c["url"])
            if digest in used_hashes:
                continue  # identical file under another page: deduplicate
            used_hashes.add(digest)
            picked = (c, hits, path, digest)
            break
        if picked is None:
            missing.append({"scene": scene["id"], "queries": plan["queries"]})
        else:
            chosen.append((scene, *picked))
    if missing:
        raise MissingFootageError(missing)
    return chosen


def _probe(path):
    p = render.probe(path)
    return p


def _cut(src, start, length, out):
    vf = ("scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:1920,"
          "setsar=1,fps=30,format=yuv420p")
    render._run([config.ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-stream_loop", "-1",
                 "-ss", f"{start:.3f}", "-i", str(src), "-t", f"{length:.3f}", "-an", "-vf", vf,
                 "-c:v", "libx264", "-preset", "medium", "-crf", "17", str(out)], timeout=900)


def render_video(sb, job_dir, out_path, cache_dir=None, search=search_commons, fetch=download):
    job_dir = pathlib.Path(job_dir)
    work = job_dir / "realistic_footage"
    work.mkdir(parents=True, exist_ok=True)
    cache = pathlib.Path(cache_dir) if cache_dir else config.ROOT / "output" / "footage_cache"
    chosen = select_footage(sb, cache, search=search, fetch=fetch)
    records, parts = [], []
    for scene, c, hits, path, digest in chosen:
        length = scene["end"] - scene["start"]
        dur = render.duration(path)
        if dur < MIN_CLIP_SECONDS:
            raise MissingFootageError([{"scene": scene["id"], "queries": scene["footage"]["queries"]}])
        start = scene["footage"].get("start")
        start = dur * 0.15 if start is None else float(start)
        start = min(max(0.0, start), max(0.0, dur - length - 0.1))
        part = work / f"scene_{scene['id']}.mp4"
        _cut(path, start, length, part)
        parts.append(part)
        records.append({"scene": scene["id"], "source": "wikimedia_commons", "title": c["title"], "page_url": c["page_url"],
                        "file_url": c["url"], "creator": c["creator"], "license": c["license"], "license_url": c["license_url"],
                        "sha256": digest, "width": c["width"], "height": c["height"], "clip_seconds": round(dur, 2),
                        "used_start": round(start, 2), "used_seconds": round(length, 2), "looped": dur < length + 0.1,
                        "query": c["query"], "keyword_hits": hits, "crop": "center cover to 1080x1920"})
    listing = work / "concat.txt"
    listing.write_text("".join(f"file '{p.name}'\n" for p in parts), encoding="utf-8")
    silent = work / "silent.mp4"
    render._run([config.ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0",
                 "-i", str(listing.resolve()), "-c", "copy", str(silent.resolve())], timeout=600)
    ass = timeline.write_caption_files(sb, job_dir)
    timeline.compose(silent, job_dir / sb["narration"]["audio_file"], ass, out_path, sb["duration"])
    (job_dir / "footage_sources.json").write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")
    credits = [f"Scene {r['scene']}: \"{r['title']}\" by {r['creator'] or 'public domain'}, {r['license']}. {r['page_url']}" for r in records]
    (job_dir / "credits.txt").write_text("\n".join(credits) + "\n", encoding="utf-8")
    return {"director": NAME, "video_path": str(out_path), "sources": records,
            "notes": "Rights-cleared Wikimedia Commons footage, no music."}


render_job = render_video






