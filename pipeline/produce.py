"""Render orchestration: check each scene clip, replace only failed scenes from stock, then render and check."""
import pathlib

from pipeline import config, graphics, quality, render, runlog, stock


def _resolve_clip(scene, idx, workdir, used, seconds=8):
    """Return (local_path, meta) for one scene. scene is a path string or a stock result dict."""
    if isinstance(scene, str):
        return scene, {}
    meta = dict(scene)
    if meta.get("path"):
        return meta["path"], meta
    if meta.get("source") == "original_motion_graphic":
        out=workdir / f"illustration_{idx:02d}.mp4"
        meta["path"]=graphics.make_scene(meta,out,seconds)
        return meta["path"],meta
    url = meta.get("url")
    if not url:
        raise ValueError(f"Scene {idx} has no path or url.")
    out = workdir / f"scene_{idx:02d}_{meta.get('source') or 'clip'}_{meta.get('id') or idx}.mp4"
    used.add(url)
    stock.download(url, out)
    meta["path"] = str(out)
    return str(out), meta


def _variants(query):
    """Same scene, shorter search words: stock sites match short words better than long sentences."""
    words = [w for w in str(query).lower().split() if len(w) > 2]
    out = [str(query)]
    if len(words) >= 2:
        out += [" ".join(words[-2:]), " ".join(words[:2])]
    out += list(reversed(words))
    seen, res = set(), []
    for v in out:
        if v and v not in seen:
            seen.add(v)
            res.append(v)
    return res
def _find_replacement(idx, query, need, workdir, used, max_tries=5):
    """Search stock for this scene only and return the first clip that passes the quality check."""
    tries = 0
    for q in _variants(query):
        try:
            res = stock.search_all(q, per_page=8)
        except Exception as e:
            runlog.log("scene_search_failed", scene=idx, query=q, error=str(e)[:160])
            continue
        while tries < max_tries * 3:
            cand = stock.pick_best(res["results"], exclude=used)
            if not cand:
                break
            tries += 1
            used.add(cand.get("url") or cand.get("path"))
            try:
                if cand.get("path"):
                    cand_path = cand["path"]
                else:
                    out = workdir / f"regen_scene_{idx:02d}_{cand.get('source')}_{cand.get('id')}.mp4"
                    cand_path = stock.download(cand["url"], out)
            except Exception as e:
                runlog.log("scene_download_failed", scene=idx, source=cand.get("source"), error=str(e)[:200])
                continue
            c2 = quality.check_clip(cand_path, need_duration=need, meta=cand)
            if c2["pass"]:
                return cand_path, cand, c2
            runlog.log("scene_candidate_failed", scene=idx, source=cand.get("source"), failed=c2["failed"])
    return None
def render_scenes(
    clips,
    audio_path,
    srt_path,
    out_path,
    durations=None,
    scene_queries=None,
    music_path=None,
    workdir=None,
    min_seconds=None,
    max_seconds=None,
):
    """Render a Short from scene clips. A failed scene is replaced alone; other scenes are kept."""
    cfg = config.load()
    vcfg = cfg.get("video", {})
    min_seconds = float(vcfg.get("min_seconds", 45)) if min_seconds is None else float(min_seconds)
    max_seconds = float(vcfg.get("max_seconds", 55)) if max_seconds is None else float(max_seconds)

    if not clips:
        raise ValueError("No clips given.")
    if scene_queries and len(scene_queries) != len(clips):
        raise ValueError("scene_queries length must match clips length")

    out_path = pathlib.Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    workdir = pathlib.Path(workdir) if workdir else out_path.parent / (out_path.stem + "_work")
    workdir.mkdir(parents=True, exist_ok=True)

    voice_dur = render.duration(audio_path)
    n = len(clips)
    durations = [float(d) for d in durations] if durations else [voice_dur / n] * n
    if len(durations) != n:
        raise ValueError("durations length must match clips length")

    used, paths, metas, clip_checks, replaced = set(), [], [], [], []
    for i, scene in enumerate(clips):
        need = durations[i]
        try:
            path, meta = _resolve_clip(scene, i, workdir, used, need)
            chk = quality.check_clip(path, need_duration=need, meta=meta)
        except Exception as exc:
            if not scene_queries or config.env("GITHUB_ACTIONS") != "true":
                raise
            # Respect provider limits and continue with original art, not repeat blocked requests.
            runlog.log("scene_download_failed", scene=i, error=type(exc).__name__)
            meta=graphics.descriptor(scene_queries[i], (scene.get("topic") or "Daily discovery") if isinstance(scene,dict) else "Daily discovery", i)
            path,meta=_resolve_clip(meta,i,workdir,used,need)
            chk=quality.check_clip(path,need_duration=need,meta=meta)
        if not chk["pass"] and scene_queries and scene_queries[i]:
            query = scene_queries[i]
            runlog.log("scene_regenerate", scene=i, query=query, failed=chk["failed"])
            if config.env("GITHUB_ACTIONS") == "true":
                fallback=graphics.descriptor(query,meta.get("topic") or "Daily discovery",i)
                fallback_path,fallback=_resolve_clip(fallback,i,workdir,used,need)
                found=(fallback_path,fallback,quality.check_clip(fallback_path,need_duration=need,meta=fallback))
            else:
                found = _find_replacement(i, query, need, workdir, used)
            if found:
                path, meta, chk = found
                replaced.append({"scene": i, "query": query, "source": meta.get("source"), "title": meta.get("title")})
        if not chk["pass"]:
            raise RuntimeError(f"Scene {i} quality check failed: {chk['failed']}")
        paths.append(path)
        metas.append(meta)
        clip_checks.append(chk)

    watermark = vcfg.get("watermark_text") or None
    result = render.render(
        paths, audio_path, srt_path, out_path, music=music_path, durations=durations,
        min_seconds=min_seconds, max_seconds=max_seconds, watermark_text=watermark,
    )
    vchk = quality.check_video(out_path, srt_path=srt_path, min_seconds=min_seconds, max_seconds=max_seconds)
    if not vchk["pass"]:
        raise RuntimeError(f"Video quality check failed: {vchk['failed']}")
    return {
        "video_path": str(out_path),
        "duration": result["duration"],
        "scenes": n,
        "replaced_scenes": replaced,
        "checks": vchk,
        "clip_checks": clip_checks,
        "source_credits": [{k: m.get(k) for k in ("source", "id", "title", "page_url", "creator", "license", "license_url")} for m in metas],
    }
