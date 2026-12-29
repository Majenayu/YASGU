"""Daily Short build (NO upload). Used by .github/workflows/daily-render.yml.

Flow: pick niche + language + voice -> script (OpenRouter or built-in bank) -> real stock clips
(multi-source) -> Edge-TTS voice -> word captions -> FFmpeg 1080x1920 with captions and the
awesomecontents watermark -> thumbnail -> quality check -> queue item status pending_approval.

Usage:
    python scripts/daily_render.py [--niche facts] [--language en] [--voice en-US-GuyNeural] [--force]
"""
import argparse
import datetime
import json
import os
import pathlib
import random
import re
import sys
import time
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import field_stories
from pipeline import graphics
from pipeline import (  # noqa: E402
    budget, captions, config, metadata, niche as niche_mod, produce, queue, render, runlog, script as script_mod, stock,
    thumbnail, topic_rules, voice as voice_mod,
)


def _slug(text):
    s = "-".join(re.findall(r"[a-z0-9]+", str(text).lower()))[:34].strip("-")
    return s or "short"


def _set_output(**kw):
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as f:
        for k, v in kw.items():
            v = str(v).replace("\n", " ").replace("\r", " ")
            f.write(f"{k}={v}\n")


def _pick_voice(cfg, niche, language=None, voice=None):
    voices = cfg.get("voices", {})
    if voice:
        if voice not in voices.values():
            raise SystemExit(f"Voice not in config.json voices: {voice}")
        lang = "hi" if voice.startswith("hi-") else "en"
        return lang, voice
    if language:
        if language not in cfg.get("languages", ["hi", "en"]):
            raise SystemExit(f"Language not in config.json languages: {language}")
        rng = random.Random(datetime.date.today().isoformat() + "-voice-" + language)
        gender = rng.choice(["male", "female"])
        return language, voices[f"{language}_{gender}"]
    lang, _gender, v = config.today_voice_language(cfg)
    return lang, v


_STOP = {"person", "people", "close", "view", "shot", "the", "and", "with", "from", "into", "over", "near", "his", "her", "its"}


def _query_variants(query, topic):
    """Stock sites differ: Pexels/Pixabay like natural words, Mixkit/Coverr need 1-2 short words."""
    q = " ".join(str(query).split())
    words = [w for w in re.findall(r"[a-z]+", q.lower()) if len(w) > 2 and w not in _STOP]
    variants = [q]
    if len(words) >= 2:
        variants += [" ".join(words[-2:]), " ".join(words[:2])]
    variants += list(reversed(words))
    topic_words = [w for w in re.findall(r"[a-zA-Z]+", str(topic).lower()) if len(w) > 2 and w not in _STOP]
    if len(topic_words) >= 2:
        variants.append(" ".join(topic_words[:2]))
    variants += list(reversed(topic_words))[:1]
    seen, out = set(), []
    for v in variants:
        v = v.strip()
        if v and v not in seen:
            seen.add(v)
            out.append(v)
    return out


def _clip_for_scene(query, topic, exclude=None):
    """Find one good vertical real stock clip for a scene. Tries shorter query words when needed."""
    exclude = set(exclude or [])
    for q in _query_variants(query, topic):
        try:
            res = stock.search_all(q, per_page=6)
        except Exception as e:
            runlog.log("scene_search_failed", query=q, error=f"{type(e).__name__}: {str(e)[:160]}")
            continue
        cand = stock.pick_best(res["results"], exclude=exclude)
        if cand:
            if q != query:
                runlog.log("scene_query_fallback", query=query, used=q, source=cand.get("source"))
            return cand
    return None


class StockUnavailable(RuntimeError):
    """No eligible footage found for a scene; never release an incomplete Short."""


def _preflight_clips(data, guard, prepared=None):
    clips, used_urls = [], set()
    cloud = config.env("GITHUB_ACTIONS") == "true"
    has_stock_key = bool(config.env("PEXELS_API_KEY") or config.env("PIXABAY_API_KEY"))
    # A stock quota or unavailable API must not halt the daily preview.
    for idx, query in enumerate(data["scenes"]):
        guard.check()
        candidate = prepared[idx] if prepared else None
        if not candidate and (not cloud or has_stock_key):
            candidate = _clip_for_scene(query, data["topic"], exclude=used_urls)
        if not candidate and cloud:
            candidate = graphics.descriptor(query, data["topic"], idx)
        if not candidate:
            raise StockUnavailable(f"No eligible stock footage for scene: {query}")
        if candidate.get("url") or candidate.get("path"):
            used_urls.add(candidate.get("url") or candidate.get("path"))
        clips.append(candidate)
    return clips


def _script_candidates(first, niche, language, exact=False, allow_other_niche=False):
    yield {**first, "niche": niche}
    if exact:
        return
    seen = {first["topic"]}
    groups = [niche] + (["facts"] if allow_other_niche and niche != "facts" else [])
    for group in groups:
        for data in script_mod.BUILTIN.get(language, {}).get(group, []):
            if data["topic"] in seen or topic_rules.topic_used(data["topic"]):
                continue
            seen.add(data["topic"])
            yield {"topic": data["topic"], "script": script_mod._norm(data["script"]),
                   "scenes": list(data["scenes"]), "source": "builtin_stock_fallback", "niche": group}


def _choose_renderable_script(first, niche, language, guard, *, exact=False, allow_other_niche=False, folder=None):
    last = None
    for index, data in enumerate(_script_candidates(first, niche, language, exact, allow_other_niche)):
        if index >= 4:
            break
        try:
            ready = None
            if folder and config.env("GITHUB_ACTIONS") == "true" and not _has_keys():
                ready = field_stories.keyless_stock(data, folder, guard)
            return data, _preflight_clips(data, guard, ready)
        except StockUnavailable as exc:
            last = exc
            runlog.log("stock_preflight_failed", topic=data["topic"], niche=data["niche"])
    raise last or StockUnavailable("No candidate script had eligible footage.")


def _has_keys():
    return bool(config.env("PEXELS_API_KEY") or config.env("PIXABAY_API_KEY"))


def build(niche=None, language=None, voice=None, music=None, force=False, use_llm=True, test=False):
    cfg = config.load()
    auto_niche = niche is None
    queue.set_test_mode(bool(test))
    s = budget.status()
    old = None
    if not test:
        old = next((i for i in queue.list_items() if i["status"] == "needs_regenerate"
                    and not i.get("youtube_video_id") and not i.get("test")
                    and (not niche or i["niche"] == niche)), None)
    if old:
        niche = old["niche"]
        language = old.get("language") or language
        voice = old.get("voice") or voice
        force = True
    if s["kill_switch"]:
        return {"ok": False, "skipped": "Kill switch is ON. All jobs stopped."}
    if s["left_seconds"] <= 0:
        return {"ok": False, "skipped": "Daily run limit reached (5 hours). Hard stop."}
    if s.get("videos_today", 0) >= s.get("daily_video_target", 1) and not force and not test:
        return {"ok": False, "skipped": f"Daily video target reached ({s.get('videos_today', 0)}/{s.get('daily_video_target', 1)}). Use force=true for an extra video."}

    niche_reason = "chosen by Majen" if niche else None
    if not niche:
        niche, niche_reason = niche_mod.pick_niche(cfg=cfg)
    runlog.log("niche_chosen", niche=niche, reason=niche_reason, test=bool(test))
    niches = cfg.get("niches_test", [])
    if niches and niche not in niches:
        raise SystemExit(f"Niche must be one of {niches}")
    lang, voice_name = _pick_voice(cfg, niche, language=language, voice=voice)

    started = time.monotonic()
    with budget.session("daily_render") as guard, tempfile.TemporaryDirectory(prefix="yasgu-") as temp:
        folder = pathlib.Path(temp)
        film = None
        # Preserve exact regeneration requests and explicitly chosen non-facts niches.
        if (auto_niche or niche == "facts") and "facts" in niches and (old or not _has_keys()):
            film = field_stories.documentary(lang, folder, guard, requested=old["topic"] if old else None)
        if film:
            data, clips = film
            niche_reason = "Original narration with matching NASA recordings"
        elif old and old.get("scene_queries"):
            data = {"topic": old["topic"], "script": old["script"], "scenes": old["scene_queries"],
                    "source": "regeneration"}
        else:
            data = script_mod.get_daily_script(niche, lang, use_llm=use_llm)
        if not film:
            data, clips = _choose_renderable_script(data, niche, lang, guard, folder=folder,
                exact=bool(old and old.get("scene_queries")), allow_other_niche=auto_niche and not old)
        niche = data["niche"]
        topic, text, scene_queries = data["topic"], data["script"], data["scenes"]
        runlog.log("scene_clips_picked", count=len(clips), sources=sorted({str(x.get('source')) for x in clips}))

        today = datetime.date.today().isoformat()
        out_dir = config.OUTPUT_DIR / ("test" if test else "") / f"{today}_{niche}_{_slug(topic)}"
        if out_dir.exists() and not old:
            out_dir = out_dir.with_name(out_dir.name + "-" + str(time.time_ns()))
        if old:
            out_dir = out_dir.with_name(out_dir.name + "-retry-" + old["id"] + "-" + str(int(time.time())))
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "script.txt").write_text(text, encoding="utf-8")

        min_s = float(cfg.get("video", {}).get("min_seconds", 45))
        max_s = float(cfg.get("video", {}).get("max_seconds", 55))
        target_s = (min_s + max_s) / 2.0
        guard.check()
        v = voice_mod.make_voice(text, voice_name, out_dir / "voice.mp3")
        v_dur = render.duration(v["audio_path"])
        if not min_s + 0.2 <= v_dur <= max_s - 0.2:
            # Rate is absolute, not cumulative. Make one natural TTS correction,
            # then compensate the residual with pitch-preserving audio retiming.
            pct = max(-35, min(35, int(round((v_dur / target_s - 1) * 100))))
            if pct:
                runlog.log("voice_rate_adjust", duration=round(v_dur, 2), rate=f"{pct:+d}%")
                v = voice_mod.make_voice(text, voice_name, out_dir / "voice.mp3", rate=f"{pct:+d}%")
        v_dur = voice_mod.fit_duration(v["audio_path"], min_s, max_s)
        guard.check()
        c = captions.make_captions(v["audio_path"], out_dir / "captions.srt")

        guard.check()
        r = produce.render_scenes(
            clips, v["audio_path"], c["srt_path"], out_dir / "final.mp4",
            scene_queries=None if film else scene_queries, music_path=music or None, workdir=out_dir / "final_work",
        )

        meta = metadata.build_metadata(topic, niche, text, lang)
        if film:
            meta["thumbnail_text"] = data["cover"]
            meta["hashtags"] = ["#Shorts", "#Space", "#Science", "#awesomecontents"]
            meta["tags"] = ["space", "science", "NASA", "aurora" if "ISS" in scene_queries[0] else "solar physics",
                            "awesomecontents", "shorts", lang]
            meta["description"] = text + "\n\n" + " ".join(meta["hashtags"])
        meta = metadata.with_credits(meta, r.get("source_credits", []))
        (out_dir / "metadata.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
        # Use a clean source frame for documentaries, without burned captions.
        thumb = thumbnail.make_thumbnail(
            clips[0]["path"] if film else out_dir / "final.mp4",
            out_dir / "thumbnail.jpg", meta["thumbnail_text"],
            watermark=meta["watermark"],
        )

        rel = lambda p: str(pathlib.Path(p).relative_to(config.ROOT)).replace("\\", "/")  # noqa: E731
        item = queue.add(
            topic, niche, text,
            video_path=rel(out_dir / "final.mp4"),
            checks=r["checks"], duration=r["duration"], language=lang, voice=voice_name,
            thumbnail_path=rel(thumb["thumbnail_path"]), metadata=meta,
        )
        item = queue.update(item["id"], scene_queries=scene_queries,
                            replaces_id=old["id"] if old else None,
                            source_credits=r.get("source_credits", []))
        if old and os.environ.get("GITHUB_ACTIONS") != "true":
            queue.set_status(old["id"], "rejected")
            queue.update(old["id"], replaced_by=item["id"])
        if os.environ.get("GITHUB_ACTIONS") == "true" and not test:
            queue.set_status(item["id"], "needs_preview")
        if not test:
            topic_rules.mark_used(topic)
            budget.add_video()
        runlog.log(
            "daily_done", item_id=item["id"], niche=niche, topic=topic, language=lang, voice=voice_name,
            duration=r["duration"], scenes=r["scenes"], replaced=len(r["replaced_scenes"]),
            spent_seconds=round(time.monotonic() - started, 1),
        )
        summary = {
            "ok": True, "test": bool(test), "niche_reason": niche_reason, "item_id": item["id"], "status": item["status"], "topic": topic, "niche": niche,
            "language": lang, "voice": voice_name, "duration": r["duration"],
            "checks_pass": bool(r["checks"].get("pass")), "script_source": data["source"],
            "out_dir": rel(out_dir), "video": rel(out_dir / "final.mp4"),
            "thumbnail": rel(thumb["thumbnail_path"]),
        }
        _set_output(
            item_id=item["id"], topic=topic, niche=niche, language=lang, voice=voice_name,
            duration=r["duration"], out_dir=rel(out_dir), video=rel(out_dir / "final.mp4"),
            thumbnail=rel(thumb["thumbnail_path"]),
        )
        return summary


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build one daily Short and queue it as pending_approval. No upload.")
    ap.add_argument("--niche", default=None)
    ap.add_argument("--language", default=None)
    ap.add_argument("--voice", default=None)
    ap.add_argument("--music", default=None, help="Path to a soft music file (optional)")
    ap.add_argument("--force", action="store_true", help="Run even if the daily video target is reached")
    ap.add_argument("--test", action="store_true", help="Test run: separate queue/test_queue.json, never uploadable, not counted in the daily target")
    ap.add_argument("--no-llm", action="store_true", help="Skip OpenRouter and use the built-in script bank")
    args = ap.parse_args(argv)
    def save_status(status, message):
        if os.environ.get("GITHUB_ACTIONS") == "true" and not args.test:
            path = config.ROOT / "data" / "last_render.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            run_id = os.environ.get("GITHUB_RUN_ID", "")
            path.write_text(json.dumps({"status": status, "message": message,
                "updated": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                "run_id": run_id if run_id.isdigit() else None}, indent=2), encoding="utf-8")
    try:
        res = build(niche=args.niche or None, language=args.language or None, voice=args.voice or None,
                    music=args.music or None, force=args.force, use_llm=not args.no_llm, test=args.test)
    except StockUnavailable:
        save_status("failed_stock", "No suitable licensed stock footage. Add a free Pexels or Pixabay key, then retry.")
        raise
    except Exception:
        save_status("failed", "The render failed. View the GitHub Actions run for details.")
        raise
    save_status("rendered" if res.get("ok") else "skipped",
                "Render completed; waiting for the preview release." if res.get("ok") else "No new render was needed or the pipeline is paused.")
    print(json.dumps(res, ensure_ascii=False))
    if not res.get("ok") and res.get("skipped"):
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
