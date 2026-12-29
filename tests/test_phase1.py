"""Phase 1 tests: MCP tools, stock search, voice/captions, render, quality, queue, budget, upload guard."""
import importlib.util
import json
import os
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline import budget, captions, config, produce, quality, queue, render, runlog, stock, upload, voice  # noqa: E402


def _ff(*args):
    subprocess.run(
        [config.ffmpeg_bin(), "-y", "-hide_banner", "-loglevel", "error", *args],
        check=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


@pytest.fixture
def tmp_budget(tmp_path, monkeypatch):
    monkeypatch.setattr(budget, "FILE", tmp_path / "budget.json")
    monkeypatch.setattr(budget, "KILL_FILE", tmp_path / "kill_switch.json")
    return tmp_path


# ---------- config / .env ----------

def test_env_loaded_without_printing(tmp_path, monkeypatch, capsys):
    env_file = tmp_path / ".env"
    env_file.write_text("# comment\n[BAD LINE]\nYASGU_TEST_SECRET=super-secret-value-123\n", encoding="utf-8")
    keys = config.load_env(env_file)
    out = capsys.readouterr()
    assert keys == ["YASGU_TEST_SECRET"]
    assert os.environ["YASGU_TEST_SECRET"] == "super-secret-value-123"
    assert "super-secret-value-123" not in (out.out + out.err)
    monkeypatch.delenv("YASGU_TEST_SECRET", raising=False)


def test_runlog_masks_secret_fields(capsys):
    entry = runlog.log("unit", api_key="abc", token="xyz", note="ok")
    assert entry["api_key"] == "***"
    assert entry["token"] == "***"
    assert entry["note"] == "ok"
    assert "abc" not in json.dumps(entry) and "xyz" not in json.dumps(entry)


# ---------- budget / kill switch ----------

def test_budget_hard_stop(tmp_budget):
    s = budget.status()
    assert s["limit_seconds"] == 18000 and s["left_seconds"] == 18000 and budget.can_run()
    s = budget.add(20000)
    assert s["left_seconds"] == 0 and s["can_run"] is False and not budget.can_run()
    with pytest.raises(budget.BudgetExceeded):
        with budget.session("blocked_step"):
            pass


def test_budget_session_charges_used_time(tmp_budget):
    with budget.session("unit_step"):
        pass
    s = budget.status()
    assert s["used_seconds"] >= 0 and s["left_seconds"] == 18000 - s["used_seconds"]
    budget.add(18001)
    with pytest.raises(budget.BudgetExceeded):
        with budget.session("step_after_stop"):
            pass


def test_kill_switch_stops_jobs_and_sticks(tmp_budget, monkeypatch):
    budget.set_kill(True)
    assert budget.status()["kill_switch"] is True and not budget.can_run()
    with pytest.raises(budget.KillSwitchOn):
        with budget.session("blocked_step"):
            pass
    # Next day: kill switch must stay on (it was not cleared by the day reset)
    monkeypatch.setattr(budget, "_today", lambda: "2999-01-01")
    assert budget.status()["kill_switch"] is True and not budget.can_run()
    budget.set_kill(False)
    assert budget.can_run() is True


# ---------- stock search ----------

def test_pexels_without_key_reports_missing_env(monkeypatch):
    monkeypatch.delenv("PEXELS_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="PEXELS_API_KEY"):
        stock.search_pexels("ocean")


def test_search_all_multi_source_and_local(tmp_path, monkeypatch):
    clips = tmp_path / "clips"
    clips.mkdir()
    (clips / "ocean_waves.mp4").write_bytes(b"fake")
    (clips / "city_night.mp4").write_bytes(b"fake")
    monkeypatch.setattr(stock, "local_clip_dirs", lambda: [clips])
    monkeypatch.setitem(stock.SOURCES, "pexels", lambda q, per_page=5: [stock._item("pexels", id=1, url="u1", width=1080, height=1920, duration=8)])
    monkeypatch.setitem(stock.SOURCES, "pixabay", lambda q, per_page=5: [stock._item("pixabay", id=2, url="u2", width=1080, height=1920, duration=9)])
    monkeypatch.setitem(stock.SOURCES, "ai_fallback", lambda q, per_page=5: (_ for _ in ()).throw(RuntimeError("ai_fallback not configured")))
    res = stock.search_all("ocean", sources=["pexels", "pixabay", "local_clips", "ai_fallback"])
    sources = {r["source"] for r in res["results"]}
    assert {"pexels", "pixabay", "local_clips"} <= sources
    assert [e["source"] for e in res["errors"]] == ["ai_fallback"]
    local = [r for r in res["results"] if r["source"] == "local_clips"]
    assert len(local) == 1 and local[0]["path"].endswith("ocean_waves.mp4")


def test_pick_best_prefers_vertical_hd_and_skips_watermark():
    results = [
        {"source": "a", "url": "landscape", "width": 1920, "height": 1080, "duration": 10},
        {"source": "b", "url": "watermarked", "width": 1080, "height": 1920, "duration": 10, "watermarked": True},
        {"source": "c", "url": "lowres", "width": 480, "height": 854, "duration": 10},
        {"source": "d", "url": "short", "width": 1080, "height": 1920, "duration": 1},
        {"source": "e", "url": "good", "width": 1080, "height": 1920, "duration": 8},
    ]
    best = stock.pick_best(results)
    assert best["url"] == "good"
    assert stock.pick_best(results, exclude={"good"}) is None


# ---------- voice / captions ----------

def test_voice_rejects_bad_input(tmp_path):
    with pytest.raises(ValueError, match="not in config.json"):
        voice.make_voice("hello", "xx-XX-Unknown", tmp_path / "a.mp3")
    with pytest.raises(ValueError, match="empty"):
        voice.make_voice("   ", "en-US-GuyNeural", tmp_path / "a.mp3")


def test_captions_word_level_from_timings(tmp_path):
    audio = tmp_path / "voice.mp3"
    audio.write_bytes(b"fake")
    words = [
        {"word": "Ocean", "start": 0.0, "end": 0.4},
        {"word": "waves", "start": 0.4, "end": 0.8},
        {"word": "hit", "start": 0.8, "end": 1.0},
        {"word": "the", "start": 1.0, "end": 1.2},
        {"word": "rock.", "start": 1.2, "end": 1.7},
        {"word": "Listen", "start": 1.9, "end": 2.3},
        {"word": "now.", "start": 2.3, "end": 2.8},
    ]
    voice.words_path_for(audio).write_text(json.dumps(words), encoding="utf-8")
    out = tmp_path / "captions.srt"
    res = captions.make_captions(audio, out)
    text = out.read_text(encoding="utf-8")
    assert res["source"] == "edge-tts-word-boundaries"
    assert res["cues"] == 3  # "Ocean waves hit" | "the rock." | "Listen now."
    cues = [c for c in text.split("\n\n") if c.strip()]
    for cue in cues:
        lines = cue.strip().splitlines()
        assert "-->" in lines[1]
        assert len(lines[2].split()) <= captions.MAX_WORDS_PER_CUE
    assert "00:00:00,000 --> " in text
    # cue times never overlap
    times = quality._srt_times(out)
    assert all(times[i][1] <= times[i + 1][0] + 0.001 for i in range(len(times) - 1))


def test_captions_fail_without_word_timings(tmp_path, monkeypatch):
    audio = tmp_path / "voice.mp3"
    audio.write_bytes(b"fake")
    monkeypatch.setattr(captions, "_words_from_whisper", lambda p: None)
    with pytest.raises(RuntimeError, match="No word timings"):
        captions.make_captions(audio, tmp_path / "x.srt")


# ---------- render + quality ----------

@pytest.fixture
def media(tmp_path):
    c1 = tmp_path / "clip1.mp4"
    c2 = tmp_path / "clip2.mp4"
    _ff("-f", "lavfi", "-i", "testsrc2=size=1080x1920:rate=30:duration=1.2", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(c1))
    _ff("-f", "lavfi", "-i", "testsrc2=size=1080x1920:rate=30:duration=1.2", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(c2))
    audio = tmp_path / "voice.mp3"
    _ff("-f", "lavfi", "-i", "sine=frequency=440:duration=2.2", "-c:a", "libmp3lame", str(audio))
    srt = tmp_path / "captions.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:00,900\nReal ocean waves\n\n2\n00:00:01,000 --> 00:00:02,100\nListen now\n\n", encoding="utf-8")
    return {"c1": c1, "c2": c2, "audio": audio, "srt": srt, "dir": tmp_path}


def test_quality_check_clip(media):
    good = quality.check_clip(media["c1"], need_duration=1.0)
    assert good["pass"], good
    assert good["width"] == 1080 and good["height"] == 1920
    wm = quality.check_clip(media["c1"], need_duration=1.0, meta={"watermarked": True})
    assert not wm["pass"] and "no_watermark" in wm["failed"]
    too_long = quality.check_clip(media["c1"], need_duration=5.0)
    assert "duration" in too_long["failed"]


def test_render_video_and_quality_check(media):
    out = media["dir"] / "out.mp4"
    res = render.render([media["c1"], media["c2"]], media["audio"], media["srt"], out, durations=[1.1, 1.1], min_seconds=1.5, max_seconds=2.5, enforce_duration=True)
    assert out.exists() and 1.5 <= res["duration"] <= 2.5
    data = render.probe(out)
    vs = next(s for s in data["streams"] if s["codec_type"] == "video")
    assert (vs["width"], vs["height"]) == (1080, 1920)
    assert render.has_audio(out)
    chk = quality.check_video(out, srt_path=media["srt"], min_seconds=1.5, max_seconds=4.0)
    assert chk["pass"], chk
    bad = quality.check_video(out, srt_path=media["srt"], min_seconds=45, max_seconds=55)
    assert not bad["pass"] and "duration" in bad["failed"]


def test_render_scenes_replaces_only_failed_scene(media, monkeypatch):
    replacement = media["dir"] / "ocean_good.mp4"
    replacement.write_bytes(media["c1"].read_bytes())
    monkeypatch.setattr(produce.stock, "search_all", lambda q, **kw: {"query": q, "count": 1, "results": [{"source": "pexels", "id": 9, "path": str(replacement), "width": 1080, "height": 1920, "duration": 9, "title": "ocean", "watermarked": False}], "errors": []})
    clips = [
        {"path": str(media["c1"])},
        {"path": str(media["c1"]), "watermarked": True},  # fails -> regenerate scene 1 only
    ]
    out = media["dir"] / "short.mp4"
    res = produce.render_scenes(clips, media["audio"], media["srt"], out, durations=[1.1, 1.1], scene_queries=["ocean", "ocean"], min_seconds=1.5, max_seconds=2.5)
    assert [r["scene"] for r in res["replaced_scenes"]] == [1]
    assert res["checks"]["pass"] is True
    assert pathlib.Path(res["video_path"]).exists()


def test_render_scenes_fails_when_scene_cannot_be_fixed(media, monkeypatch):
    monkeypatch.setattr(produce.stock, "search_all", lambda q, **kw: {"query": q, "count": 0, "results": [], "errors": []})
    clips = [{"path": str(media["c1"]), "watermarked": True}]
    with pytest.raises(RuntimeError, match="Scene 0 quality check failed"):
        produce.render_scenes(clips, media["audio"], media["srt"], media["dir"] / "bad.mp4", durations=[2.1], scene_queries=["ocean"], min_seconds=1.5, max_seconds=2.5)


# ---------- queue / upload ----------

@pytest.fixture
def tmp_queue(tmp_path, monkeypatch, tmp_budget):
    monkeypatch.setattr(queue, "FILE", tmp_path / "queue.json")
    monkeypatch.setattr(queue, "VIEWS_FILE", tmp_path / "views.json")
    video = tmp_path / "video.mp4"
    video.write_bytes(b"fake video")
    return {"dir": tmp_path, "video": video}


def test_queue_approval_flow_and_upload_guard(tmp_queue, monkeypatch):
    calls = []

    def fake_upload(video_path, title, description, **kw):
        calls.append({"video_path": str(video_path), "title": title, **kw})
        return "VID123"

    monkeypatch.setattr(upload, "upload_video", fake_upload)
    item = queue.add("Ocean facts", "facts", "Script text", str(tmp_queue["video"]), checks={"pass": True})
    assert item["status"] == "pending_approval"
    with pytest.raises(PermissionError):
        upload.upload_approved(item["id"])
    assert calls == []

    item = queue.set_status(item["id"], "rejected")
    assert item["status"] == "rejected"
    with pytest.raises(PermissionError):
        upload.upload_approved(item["id"])

    queue.set_status(item["id"], "pending_approval")
    item = queue.set_status(item["id"], "approved")
    res = upload.upload_approved(item["id"])
    assert res["privacy"] == "public" and res["youtube_video_id"] == "VID123"
    assert len(calls) == 1
    assert queue.get(item["id"])["status"] == "uploaded_private"
    with pytest.raises(RuntimeError, match="already uploaded"):
        upload.upload_approved(item["id"])
    with pytest.raises(ValueError):
        queue.set_status(item["id"], "approved")  # uploaded items are locked


def test_upload_guard_kill_switch_and_bad_niche(tmp_queue, monkeypatch):
    with pytest.raises(ValueError):
        queue.add("t", "unknown-niche", "s", str(tmp_queue["video"]))
    item = queue.add("t", "money", "s", str(tmp_queue["video"]))
    queue.set_status(item["id"], "approved")
    budget.set_kill(True)
    with pytest.raises(budget.KillSwitchOn):
        upload.upload_approved(item["id"])


def test_views_per_niche(tmp_queue):
    a = queue.add("facts 1", "facts", "s", str(tmp_queue["video"]))
    b = queue.add("money 1", "money", "s", str(tmp_queue["video"]))
    queue.set_status(a["id"], "approved")
    queue.set_status(b["id"], "approved")
    queue.mark_uploaded(a["id"], "vidA")
    queue.mark_uploaded(b["id"], "vidB")
    queue.record_views("facts", "vidA", 100)
    queue.record_views("money", "vidB", 500)
    queue.record_views("facts", "vidA", 150)  # update, not add
    stats = {r["niche"]: r["total_views"] for r in queue.niche_stats()}
    assert stats == {"money": 500, "facts": 150}
    assert queue.get(a["id"])["views"] == 150


# ---------- MCP tools ----------

def test_mcp_tools_registered_and_callable(monkeypatch):
    spec = importlib.util.spec_from_file_location("yasgu_tools_under_test", ROOT / "mcp" / "yasgu_tools.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    required = {"search_stock_video", "make_voice", "make_captions", "render_video", "queue_for_approval", "budget", "upload_approved", "kill_switch"}
    assert required <= {fn.__name__ for fn in mod.TOOLS}
    assert mod.mcp is not None, "mcp package missing"
    names = {t.name for t in mod.mcp._tool_manager.list_tools()}
    assert required <= names
    b = mod.budget()
    assert "left_seconds" in b and "kill_switch" in b
    monkeypatch.setattr(mod, "queue_add", lambda *a, **k: {"id": "x", "status": "pending_approval"})
    with pytest.raises(ValueError, match="Quality check failed"):
        mod.queue_for_approval("t", "facts", "s", str(ROOT / "nope.mp4"), checks={"pass": False, "failed": ["duration"]})
