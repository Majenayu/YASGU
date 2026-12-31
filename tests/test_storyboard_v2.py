"""T-02 (plan.md 12): storyboard v2 and variable duration. v1 jobs keep building, validating and hashing the same."""
import copy
import json
import pathlib
import shutil
import subprocess

import pytest

from pipeline import config, previews
from pipeline.directors import stories, storyboard as sbm, timeline


def make_story(seconds=30.0, **extra):
    """A 30 s story in the plan.md 2.1 contract (different from the built-in one)."""
    segs = [
        ("s1", "An octopus has three hearts, and two of them stop when it swims.", "octopus", "hearts"),
        ("s2", "That is why octopuses prefer crawling over swimming, because swimming leaves them tired.", "crawling", "swimming"),
        ("s3", "Their blood is blue, thanks to copper, which carries oxygen in cold water.", "blood", "copper"),
        ("s4", "So the next time you see one crawl, you know it is saving its hearts.", "crawl", "hearts"),
    ]
    story = {"slug": "octopus-three-hearts", "topic": "Why Octopuses Have Three Hearts", "voice": "en-US-GuyNeural",
             "target_seconds": seconds,
             "segments": [{"id": i, "text": text,
                           "stickman": {"setting": "desk", "template": "hook", "cues": [{"id": "c1", "on": a}, {"id": "c2", "on": b}]},
                           "footage": {"queries": [a], "keywords": [a], "exclude": []}} for i, text, a, b in segs]}
    story.update(extra)
    return story


def tts_for(end_at):
    def tts(text, voice, out_path, rate=None):
        words = text.split()
        step = (end_at - 0.1) / len(words)
        pathlib.Path(out_path).write_bytes(b"fake-audio-" + text.encode())
        return [{"word": w.strip(".,?!"), "start": round(0.1 + i * step, 3), "end": round(0.1 + (i + 0.85) * step, 3)}
                for i, w in enumerate(words)]
    return tts


# ---------------- speech window ----------------

def test_speech_window_matches_the_old_fixed_values_at_20s():
    target, window = timeline.speech_window(20.0)
    assert target == timeline.SPEECH_END_TARGET and window == timeline.SPEECH_END_RANGE


@pytest.mark.parametrize("d, target, window", [(30, 29.0, (27.8, 29.7)), (45, 44.0, (42.8, 44.7)), (15, 14.0, (12.8, 14.7))])
def test_speech_window_scales_with_duration(d, target, window):
    assert timeline.speech_window(d) == (target, window)


@pytest.mark.parametrize("d", [5, 9.9, 61, 120])
def test_unsupported_durations_are_refused(d):
    with pytest.raises(ValueError):
        timeline.speech_window(d)


def test_narration_for_30s_must_end_in_the_30s_window(tmp_path):
    words, rate = timeline.synthesize_narration("a b c d e f g h", "v", tmp_path / "n.mp3", tts=tts_for(29.3), duration=30)
    assert 27.8 <= words[-1]["end"] <= 29.7
    with pytest.raises(RuntimeError, match="outside"):
        timeline.synthesize_narration("a b c d e f g h", "v", tmp_path / "n.mp3", tts=tts_for(19.0), duration=30,
                                      target=19.0)


# ---------------- v1 unchanged ----------------

def test_builtin_story_still_builds_v1_with_the_same_hash_rules(tmp_path):
    from test_directors import fake_tts
    sb = timeline.build_storyboard(stories.PROCRASTINATION, tmp_path / "j", "t1", tts=fake_tts)
    assert sb["version"] == 1 and "language" not in sb and "persona" not in sb["narration"]
    assert sbm.storyboard_hash(sb) == sb["storyboard_hash"]
    keep = {"version": 1, "topic": sb["topic"], "canvas": sb["canvas"], "duration": sb["duration"],
            "narration": {k: sb["narration"][k] for k in ("text", "voice", "rate", "audio_sha256", "words", "segments")},
            "captions": sb["captions"], "characters": sb["characters"], "scenes": sb["scenes"], "music": None}
    assert sb["storyboard_hash"] == sbm.sha256_text(sbm.canonical(keep))  # identical formula to before T-02


def test_v1_storyboard_with_v2_fields_is_refused(tmp_path):
    from test_directors import fake_tts
    sb = timeline.build_storyboard(stories.PROCRASTINATION, tmp_path / "j", "t1", tts=fake_tts)
    for mutate in (lambda b: b.update(language="en"), lambda b: b["narration"].update(engine="edge_tts"),
                   lambda b: b["scenes"][0].update(visual={})):
        bad = copy.deepcopy(sb)
        mutate(bad)
        with pytest.raises(sbm.StoryboardError, match="version 2 fields"):
            sbm.validate(bad)


# ---------------- v2 ----------------

def test_30s_story_builds_a_valid_v2_storyboard(tmp_path):
    story = make_story(language="en", brief_id="b-20261231-01")
    story["segments"][0]["visual"] = {"kind": "reaction"}
    sb = timeline.build_storyboard(story, tmp_path / "j", "j30", duration=30.0, tts=tts_for(29.2))
    assert sb["version"] == 2 and sb["duration"] == 30.0 and sb["language"] == "en" and sb["brief_id"] == "b-20261231-01"
    assert sb["scenes"][0]["start"] == 0 and sb["scenes"][-1]["end"] == 30.0 and sb["scenes"][0]["visual"] == {"kind": "reaction"}
    assert sbm.validate(sb) and sbm.storyboard_hash(sb) == sb["storyboard_hash"]
    changed = copy.deepcopy(sb)
    changed["language"] = "hi"
    assert sbm.storyboard_hash(changed) != sb["storyboard_hash"]  # v2 keys are covered by the hash


def test_v2_rejects_bad_language_and_bad_visual(tmp_path):
    sb = timeline.build_storyboard(make_story(language="en"), tmp_path / "j", "j", duration=30.0, tts=tts_for(29.2))
    bad = copy.deepcopy(sb); bad["language"] = "fr"
    with pytest.raises(sbm.StoryboardError, match="language"):
        sbm.validate(bad)
    bad = copy.deepcopy(sb); bad["scenes"][0]["visual"] = "reaction"
    with pytest.raises(sbm.StoryboardError, match="visual"):
        sbm.validate(bad)
    bad = copy.deepcopy(sb); bad["version"] = 3
    with pytest.raises(sbm.StoryboardError, match="Unsupported"):
        sbm.validate(bad)


def test_prebuilt_narration_skips_tts_and_is_recorded(tmp_path):
    audio = tmp_path / "voice_brain.mp3"
    audio.write_bytes(b"mastered narration")
    text = " ".join(s["text"] for s in make_story()["segments"])
    words = tts_for(29.0)(text, "v", tmp_path / "unused.mp3")
    pre = {"audio_file": str(audio), "words": words, "rate": "-3%", "persona": "channel_en_1", "engine": "edge_tts"}

    def no_tts(*a, **k):
        raise AssertionError("TTS must not run when narration is prebuilt")
    sb = timeline.build_storyboard(make_story(narration_prebuilt=pre), tmp_path / "j", "j", duration=30.0, tts=no_tts)
    assert sb["version"] == 2 and sb["narration"]["engine"] == "edge_tts" and sb["narration"]["persona"] == "channel_en_1"
    assert sb["narration"]["rate"] == "-3%" and (tmp_path / "j" / "narration.mp3").read_bytes() == b"mastered narration"
    assert sb["narration"]["audio_sha256"] == sbm.sha256_file(audio)


@pytest.mark.parametrize("problem", ["late", "unordered", "missing"])
def test_bad_prebuilt_narration_is_refused(tmp_path, problem):
    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"x")
    text = " ".join(s["text"] for s in make_story()["segments"])
    words = tts_for(29.0 if problem != "late" else 31.0)(text, "v", tmp_path / "u.mp3")
    if problem == "unordered":
        words[2], words[3] = words[3], words[2]
    pre = {"audio_file": str(audio if problem != "missing" else tmp_path / "nope.mp3"), "words": words}
    with pytest.raises(RuntimeError):
        timeline.build_storyboard(make_story(narration_prebuilt=pre), tmp_path / "j", "j", duration=30.0)


def test_prebuilt_word_count_must_match_the_script(tmp_path):
    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"x")
    text = " ".join(s["text"] for s in make_story()["segments"])
    words = tts_for(29.0)(text, "v", tmp_path / "u.mp3")[:-1]
    words[-1]["end"] = 29.0
    with pytest.raises(RuntimeError, match="words"):
        timeline.build_storyboard(make_story(narration_prebuilt={"audio_file": str(audio), "words": words}),
                                  tmp_path / "j", "j", duration=30.0)


# ---------------- previews.create_job_from_story ----------------

class Clip:
    def __init__(self, color):
        self.color = color

    def render_job(self, sb, job_dir, out_path, **kw):
        pathlib.Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([config.ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        f"color=c={self.color}:s=1080x1920:r=5:d={sb['duration']}", "-f", "lavfi", "-i",
                        f"sine=f=220:d={sb['duration']}", "-c:v", "libx264", "-c:a", "aac", "-shortest", str(out_path)], check=True)
        return {"sources": [{"scene": "s1"}], "notes": "fake"}


def test_30s_job_from_a_story_renders_and_verifies(monkeypatch):
    """DoD of T-02: a 30 s fake-TTS job builds and validates."""
    monkeypatch.setattr(previews, "get_director", lambda n: Clip("red"))
    job = previews.create_job_from_story(make_story(language="en"), ["stickman"], tts=tts_for(29.2), job_id="j30")
    r = job["renders"]["stickman"]
    assert job["duration"] == 30.0 and job["storyboard_version"] == 2 and job["story"] == "octopus-three-hearts"
    assert r["status"] == "preview_ready" and abs(r["duration"] - 30.0) < 0.15 and (r["width"], r["height"]) == (1080, 1920)
    board = json.loads((previews.job_dir("j30") / "storyboard.json").read_text(encoding="utf-8"))
    assert sbm.validate(board) and sbm.storyboard_hash(board) == job["storyboard_hash"]
    sha = r["sha256"]
    assert previews.approve("j30", "stickman", sha)["renders"]["stickman"]["status"] == "approved"  # same gates as v1


def test_create_job_still_uses_the_builtin_story(monkeypatch):
    from test_directors import fake_tts
    monkeypatch.setattr(previews, "get_director", lambda n: Clip("blue"))
    job = previews.create_job(tts=fake_tts, job_id="old1", directors=["stickman"])
    assert job["story"] == previews.DEFAULT_STORY
    assert job["storyboard_version"] == 1 and job["duration"] == 20.0


@pytest.mark.parametrize("story", [{}, {"slug": "x"}, "not a dict"])
def test_malformed_stories_are_refused(story):
    with pytest.raises(previews.PreviewError):
        previews.create_job_from_story(story, ["stickman"])


def test_out_of_range_duration_is_refused():
    with pytest.raises(previews.PreviewError, match="outside"):
        previews.create_job_from_story(make_story(seconds=90), ["stickman"])


# ---------------- stickman renderer ----------------

def test_stickman_renderer_accepts_v2_and_rejects_v3(tmp_path):
    from pipeline.directors import stickman
    try:
        stickman.check_ready()
    except stickman.StickmanUnavailable as e:
        pytest.skip(str(e))
    story = make_story(language="en")
    for seg in story["segments"]:
        seg["stickman"]["template"] = "hook"
        seg["stickman"]["cues"] = [{"id": "brain_pop", "on": seg["stickman"]["cues"][0]["on"]}]
    sb = timeline.build_storyboard(story, tmp_path / "j", "j", duration=30.0, tts=tts_for(29.2))
    board = tmp_path / "sb.json"
    timeline.save_storyboard(sb, board)
    r = subprocess.run([stickman.node_bin(), str(stickman.NODE_DIR / "render.js"), str(board), "x.mp4", config.ffmpeg_bin(),
                        "--frames", str(tmp_path / "f"), "1.0,25.0"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    bad = dict(sb, version=3)
    board.write_text(json.dumps(bad))
    r = subprocess.run([stickman.node_bin(), str(stickman.NODE_DIR / "render.js"), str(board), "x.mp4", config.ffmpeg_bin(),
                        "--frames", str(tmp_path / "g"), "1.0"], capture_output=True, text=True)
    assert r.returncode == 2 and "unsupported storyboard version" in r.stderr
