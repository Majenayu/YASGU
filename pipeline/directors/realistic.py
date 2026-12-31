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
        busy = [m for m in missing if m.get("reason") == "search_unavailable"]
        none = [m for m in missing if m.get("reason") != "search_unavailable"]
        parts = []
        if none:
            parts.append("No rights-cleared footage found for scene(s): " + "; ".join(f"{m['scene']}: queries {m['queries']}" for m in none))
        if busy:
            parts.append("Wikimedia Commons search was unavailable (too busy) for scene(s): "
                         + "; ".join(f"{m['scene']}: queries {m['queries']}" for m in busy) + ". Try again later")
        super().__init__(". ".join(parts))


class SearchUnavailable(RuntimeError):
    """Commons answered with an API error (for example cirrussearch-too-busy-error) after every retry."""


# Commons API errors that mean "try again later", returned with HTTP 200 and an "error" object.
RETRY_CODES = ("cirrussearch-too-busy-error", "ratelimited", "maxlag", "readonly", "internal_api_error", "cirrussearch-backend-error")
SEARCH_ATTEMPTS = 6
MIN_INTERVAL = 1.0  # seconds between Commons API calls, to stay polite and avoid the too-busy throttle
_last_call = [0.0]


def _sleep(seconds):
    time.sleep(seconds)


def _pace():
    wait = _last_call[0] + MIN_INTERVAL - time.monotonic()
    if wait > 0:
        _sleep(wait)
    _last_call[0] = time.monotonic()


def license_ok(name, creator, license_url, page_url):
    """True for public domain / CC0, CC BY with creator, page and a creativecommons.org licence URL, or an explicitly
    allowlisted provider licence (footage_providers.LICENSES) with its exact licence URL, a creator and an https page."""
    from pipeline.directors.footage_providers import LICENSES
    n = (name or "").strip()
    if n in LICENSES:
        return license_url == LICENSES[n] and bool(creator) and str(page_url or "").startswith("https://")
    if n.casefold() in PUBLIC_DOMAIN:
        return True
    if BY_RE.fullmatch(n) and creator and page_url:
        u = urllib.parse.urlparse(license_url or "")
        return u.hostname == "creativecommons.org" and u.path.startswith("/licenses/by/")
    return False


def _api_error(r):
    """The Commons API error code in a 200 reply, or None."""
    try:
        err = r.json().get("error")
    except ValueError:
        return "non-json"
    return (err or {}).get("code") if err else None


def _call(fetch, what, attempts=SEARCH_ATTEMPTS):
    """Run one Commons API request with retries. Errors that mean "busy" are retried with backoff and never read as
    "no results". Raises SearchUnavailable when Commons stays busy."""
    last = None
    for attempt in range(attempts):
        _pace()
        r = fetch()
        retry_after = r.headers.get("retry-after") if hasattr(r, "headers") else None
        if r.status_code == 200 and "json" in r.headers.get("content-type", ""):
            code = _api_error(r)
            if not code:
                return r
            if not any(code.startswith(c) for c in RETRY_CODES):
                raise RuntimeError(f"Commons API error {code} for {what}")
            last = code
        elif r.status_code in (429, 500, 502, 503, 504):
            last = f"HTTP {r.status_code}"
        else:
            r.raise_for_status()
            raise RuntimeError("Commons returned a non-JSON reply")
        if attempt + 1 < attempts:
            try:
                delay = float(retry_after) if retry_after else 0.0
            except ValueError:
                delay = 0.0
            _sleep(min(60.0, max(delay, 2.0 * (2 ** attempt))))
    raise SearchUnavailable(f"Commons search unavailable for {what} ({last})")


def search_commons(query, limit=40, attempts=SEARCH_ATTEMPTS):
    return _parse(_call(lambda: _api_get(query, limit), repr(query), attempts))


def lookup_title(title, attempts=SEARCH_ATTEMPTS):
    """Fresh licence data for one known Commons file (not a search, so it does not depend on the search cluster)."""
    r = _call(lambda: requests.get(API, headers=UA, timeout=30, params={
        "action": "query", "format": "json", "formatversion": 2, "titles": f"File:{title}", "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata", "iiextmetadatafilter": "LicenseShortName|LicenseUrl|Artist|Restrictions"}),
        repr(title), attempts)
    found = _parse(r)
    return found[0] if found and found[0].get("url") else None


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


def _host_ok(c):
    from pipeline.directors.footage_providers import HOSTS
    host = urllib.parse.urlparse(c.get("url", "")).hostname
    return host == "upload.wikimedia.org" if c.get("provider", "commons") == "commons" else host in HOSTS.get(c["provider"], ())


def usable(c):
    return (str(c.get("mime", "")).startswith("video/") and not c.get("restrictions")
            and _host_ok(c)
            and c.get("height", 0) >= MIN_HEIGHT and 0 < c.get("size", 0) <= MAX_BYTES
            and license_ok(c.get("license"), c.get("creator"), c.get("license_url"), c.get("page_url")))


def keyword_hits(c, keywords):
    title = c.get("title", "").casefold()
    return sum(1 for k in keywords if k.casefold() in title)


def rank(c, hits):
    portrait = c["height"] > c["width"]
    return (-hits, 0 if portrait or c["height"] >= 2160 else 1, c["size"])


def pick(candidates, keywords, used_ids, used_urls, exclude=(), require_hits=True, recent=None):
    """Best unused, licensed candidate whose title matches at least one scene keyword (curator rank: keyword hits,
    portrait or 4K, smaller file; clips used in the last 14 days are skipped via `recent`)."""
    pool = []
    for c in candidates:
        if not usable(c) or c["page_id"] in used_ids or c["url"] in used_urls:
            continue
        if recent is not None and recent(c):
            continue
        if any(re.search(rf"\b{re.escape(x)}\b", c.get("title", ""), re.I) for x in exclude):
            continue
        hits = keyword_hits(c, keywords)
        if hits or not require_hits:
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


def _previous_pick(scene, previous, lookup, fetch, cache_dir, used_ids, used_urls, used_hashes):
    """Reuse the clip this scene had in the last render, only if Commons still shows it as usable (fresh licence check)
    and the downloaded file still has the recorded SHA-256. Provenance is kept from the fresh lookup."""
    rec = (previous or {}).get(scene["id"])
    if not rec or not rec.get("title") or not rec.get("sha256"):
        return None
    try:
        c = lookup(rec["title"])
    except Exception as e:  # noqa: BLE001
        runlog.log("footage_previous_lookup_failed", scene=scene["id"], error=f"{type(e).__name__}: {str(e)[:120]}")
        return None
    if not c or not usable(c) or c["url"] != rec.get("file_url") or c["page_id"] in used_ids or c["url"] in used_urls:
        return None
    path = fetch(c["url"], cache_dir / f"{str(c['page_id']).replace(':', '_')}{pathlib.Path(urllib.parse.urlparse(c['url']).path).suffix or '.webm'}")
    digest = sb_mod.sha256_file(path)
    if digest != rec["sha256"] or digest in used_hashes:
        return None
    used_ids.add(c["page_id"]); used_urls.add(c["url"]); used_hashes.add(digest)
    c = {**c, "query": rec.get("query") or "previous render", "reused_from_previous": True}
    runlog.log("footage_previous_reused", scene=scene["id"], title=c["title"])
    return (c, int(rec.get("keyword_hits") or 1), path, digest)


JOKERS = ("nature", "city", "sky", "water")


def clip_key(c):
    return f"{c.get('provider', 'commons')}:{c['page_id']}"


def select_footage(sb, cache_dir, search=search_commons, fetch=download, previous=None, lookup=lookup_title, missing_out=None,
                   recent=None, broaden=False):
    """Pick one clip per scene. Returns a list of selections or raises MissingFootageError.

    previous: {scene_id: source record} from the last render of this job. Used only when the search gives no licensed
    match for a scene (for example when Commons search is too busy), and only after a fresh licence check."""
    cache_dir = pathlib.Path(cache_dir)
    used_ids, used_urls, used_hashes = set(), set(), set()
    chosen, missing = [], []
    for scene in sb["scenes"]:
        plan = scene["footage"]
        candidates, seen, unavailable = [], set(), 0
        for q in plan["queries"]:
            try:
                found = search(q)
            except Exception as e:  # one failed query must not hide the others
                unavailable += 1
                runlog.log("footage_search_failed", scene=scene["id"], query=q, error=f"{type(e).__name__}: {str(e)[:120]}")
                continue
            for c in found:
                if c["page_id"] not in seen:
                    seen.add(c["page_id"])
                    candidates.append({**c, "query": q})
        picked = None
        passes = [(candidates, True)]
        while True:
            c, hits = pick(candidates, plan["keywords"], used_ids, used_urls, plan.get("exclude", ()), recent=recent)
            if c is None and broaden and len(passes) == 1:
                # broader pass: the scene keywords themselves, then generic joker queries (any licensed clip)
                extra, seen2 = [], {x["page_id"] for x in candidates}
                for q in list(plan.get("keywords", [])) + [j for j in JOKERS if j not in plan["queries"]]:
                    try:
                        found = search(q)
                    except Exception:  # noqa: BLE001
                        continue
                    extra += [{**x, "query": q} for x in found if x["page_id"] not in seen2]
                    seen2 |= {x["page_id"] for x in found}
                candidates = candidates + extra
                passes.append((extra, False))
                c, hits = pick(candidates, plan["keywords"], used_ids, used_urls, plan.get("exclude", ()), require_hits=False, recent=recent)
            if c is None:
                break
            path = fetch(c["url"], cache_dir / f"{str(c['page_id']).replace(':', '_')}{pathlib.Path(urllib.parse.urlparse(c['url']).path).suffix or '.webm'}")
            digest = sb_mod.sha256_file(path)
            used_ids.add(c["page_id"]); used_urls.add(c["url"])
            if digest in used_hashes:
                continue  # identical file under another page: deduplicate
            used_hashes.add(digest)
            picked = (c, hits, path, digest)
            break
        if picked is None:
            picked = _previous_pick(scene, previous, lookup, fetch, cache_dir, used_ids, used_urls, used_hashes)
        if picked is None:
            reason = "search_unavailable" if unavailable == len(plan["queries"]) else "no_match"
            missing.append({"scene": scene["id"], "queries": plan["queries"], "reason": reason})
        else:
            chosen.append((scene, *picked))
    if missing and missing_out is None:
        raise MissingFootageError(missing)
    if missing_out is not None:
        missing_out.extend(missing)
    return chosen


def _probe(path):
    p = render.probe(path)
    return p


GRADE = "eq=contrast=1.05:saturation=1.08:brightness=0.01"  # one consistent grade for every clip (plan 6.5)
XFADE = 0.25  # seconds of cross-dissolve between scenes


def _cut(src, start, length, out):
    vf = ("scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:1920,"
          f"setsar=1,fps=30,{GRADE},format=yuv420p")
    render._run([config.ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-stream_loop", "-1",
                 "-ss", f"{start:.3f}", "-i", str(src), "-t", f"{length:.3f}", "-an", "-vf", vf,
                 "-c:v", "libx264", "-preset", "medium", "-crf", "17", str(out)], timeout=900)


def visuals_config():
    try:
        from pipeline.brains import config as bcfg
        return bcfg.load().get("visuals") or {}
    except Exception:  # noqa: BLE001
        return {}


def default_search(vcfg=None):
    """Commons first, then Pixabay and Pexels when their keys exist (plan 6.5 order). Results are concatenated."""
    from pipeline.directors import footage_providers as fp
    vcfg = vcfg or {}
    providers = vcfg.get("providers") or ["commons", "pixabay", "pexels"]

    def search(q):
        out, errors = [], []
        for p in providers:
            try:
                if p == "commons":
                    out += [{**c, "provider": "commons"} for c in search_commons(q)]
                elif p == "pixabay":
                    out += fp.pixabay_search(q)
                elif p == "pexels":
                    out += fp.pexels_search(q, enabled=bool(vcfg.get("pexels_license_verified")))
            except Exception as e:  # noqa: BLE001 - one provider down must not hide the others
                errors.append(e)
        if not out and errors:
            raise errors[0]
        return out
    return search


def _join(parts, lengths, out, xfade=XFADE):
    """Cross-dissolve the scene parts; each part (except the last) was cut `xfade` longer, so total length is unchanged.
    Falls back to a plain concat if ffmpeg's xfade fails."""
    if len(parts) > 1 and xfade > 0:
        inputs, chain, prev, offset = [], [], "[0:v]", 0.0
        for i, p in enumerate(parts):
            inputs += ["-i", str(p)]
        for i in range(1, len(parts)):
            offset += lengths[i - 1]
            label = f"[x{i}]" if i < len(parts) - 1 else "[out]"
            chain.append(f"{prev}[{i}:v]xfade=transition=fade:duration={xfade}:offset={offset:.3f}{label}")
            prev = label
        try:
            render._run([config.ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", *inputs, "-filter_complex", ";".join(chain),
                         "-map", "[out]", "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-pix_fmt", "yuv420p", str(out)], timeout=900)
            return "xfade"
        except Exception as e:  # noqa: BLE001
            runlog.log("footage_xfade_failed", error=str(e)[:160])
    listing = pathlib.Path(out).with_name("concat.txt")
    listing.write_text("".join(f"file '{pathlib.Path(p).resolve().as_posix()}'\n" for p in parts), encoding="utf-8")
    render._run([config.ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0",
                 "-i", str(listing.resolve()), "-c", "copy", str(pathlib.Path(out).resolve())], timeout=600)
    return "concat"


CARD_RECORD = {"source": "original_motion_graphic", "title": "Original motion graphic by YASGU Studio", "creator": "YASGU Studio",
               "license": "Original work (YASGU)", "license_url": "https://github.com/Majenayu/YASGU",
               "page_url": "https://github.com/Majenayu/YASGU"}


def scene_card(sb, scene, job_dir, out):
    """A stickman card for one scene (same storyboard, rendered with the Node renderer for the scene's time range)."""
    from pipeline.directors import stickman
    stickman.check_ready()
    board = pathlib.Path(job_dir) / "storyboard_card.json"
    timeline.save_storyboard(sb, board)
    render._run([stickman.node_bin(), str(stickman.NODE_DIR / "render.js"), str(board), str(out), config.ffmpeg_bin(),
                 "--range", f"{scene['start']},{scene['end']}"], timeout=900)
    return out


def render_video(sb, job_dir, out_path, cache_dir=None, search=None, fetch=download, lookup=lookup_title, allow_card=None,
                 history=None):
    from pipeline.directors import footage_providers as fp
    vcfg = visuals_config()
    search = search or default_search(vcfg)
    allow_card = vcfg.get("scene_card", True) if allow_card is None else allow_card
    job_dir = pathlib.Path(job_dir)
    work = job_dir / "realistic_footage"
    work.mkdir(parents=True, exist_ok=True)
    cache = pathlib.Path(cache_dir) if cache_dir else config.ROOT / "output" / "footage_cache"
    previous = None
    prev_file = job_dir / "footage_sources.json"
    if prev_file.exists():
        try:
            previous = {r["scene"]: r for r in json.loads(prev_file.read_text(encoding="utf-8")) if r.get("scene")}
        except (ValueError, TypeError, KeyError):
            previous = None
    missing = [] if allow_card else None
    recent = (lambda c: bool(fp.recently_used(clip_key(c), path=history))) if vcfg.get("avoid_recent", True) else None
    chosen = select_footage(sb, cache, search=search, fetch=fetch, previous=previous, lookup=lookup, missing_out=missing,
                            recent=recent, broaden=True)
    by_scene = {scene["id"]: (scene, c, hits, path, digest) for scene, c, hits, path, digest in chosen}
    records, parts, lengths = [], [], []
    n_scenes = len(sb["scenes"])
    for idx, scene in enumerate(sb["scenes"]):
        length = scene["end"] - scene["start"]
        cut_len = length + (XFADE if idx < n_scenes - 1 else 0.0)
        part = work / f"scene_{scene['id']}.mp4"
        if scene["id"] not in by_scene:
            try:
                card = scene_card(sb, scene, job_dir, work / f"card_{scene['id']}.mp4")
            except Exception as e:  # noqa: BLE001 - no renderer: the old explicit error
                raise MissingFootageError([m for m in (missing or []) if m["scene"] == scene["id"]] or
                                          [{"scene": scene["id"], "queries": scene["footage"]["queries"]}]) from e
            _cut(card, 0.0, cut_len, part)
            parts.append(part)
            lengths.append(length)
            records.append({"scene": scene["id"], **CARD_RECORD, "used_seconds": round(length, 2), "crop": "original 1080x1920"})
            continue
        scene, c, hits, path, digest = by_scene[scene["id"]]
        dur = render.duration(path)
        if dur < MIN_CLIP_SECONDS:
            raise MissingFootageError([{"scene": scene["id"], "queries": scene["footage"]["queries"]}])
        start = scene["footage"].get("start")
        start = dur * 0.15 if start is None else float(start)
        start = min(max(0.0, start), max(0.0, dur - cut_len - 0.1))
        _cut(path, start, cut_len, part)
        parts.append(part)
        lengths.append(length)
        provider = c.get("provider", "commons")
        records.append({"scene": scene["id"], "source": {"commons": "wikimedia_commons"}.get(provider, provider), "clip_key": clip_key(c),
                        "title": c["title"], "page_url": c["page_url"],
                        "file_url": c["url"], "creator": c["creator"], "license": c["license"], "license_url": c["license_url"],
                        "sha256": digest, "width": c["width"], "height": c["height"], "clip_seconds": round(dur, 2),
                        "used_start": round(start, 2), "used_seconds": round(length, 2), "looped": dur < length + 0.1,
                        "query": c["query"], "keyword_hits": hits, "crop": "center cover to 1080x1920",
                        "reused_from_previous": bool(c.get("reused_from_previous"))})
    silent = work / "silent.mp4"
    joined = _join(parts, lengths, silent)
    ass = timeline.write_caption_files(sb, job_dir)
    timeline.compose(silent, job_dir / sb["narration"]["audio_file"], ass, out_path, sb["duration"])
    (job_dir / "footage_sources.json").write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")
    credits = [f"Scene {r['scene']}: \"{r['title']}\" by {r['creator'] or 'public domain'}, {r['license']}. {r['page_url']}" for r in records]
    (job_dir / "credits.txt").write_text("\n".join(credits) + "\n", encoding="utf-8")
    cards = sum(1 for r in records if r["source"] == "original_motion_graphic")
    return {"director": NAME, "video_path": str(out_path), "sources": records,
            "notes": f"Rights-cleared footage ({joined}), no music" + (f"; {cards} scene card(s) of original animation" if cards else "") + "."}


render_job = render_video






