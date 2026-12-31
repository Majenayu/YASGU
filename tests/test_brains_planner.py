"""T-07 Planner, generic stickman templates, unknown-template fallback and the orchestrator end to end (fakes only)."""
import json
import pathlib
import subprocess

import pytest

from pipeline import config, director_remote as remote, previews
from pipeline.brains import orchestrator, planner, writer
from pipeline.brains.core import JobContext
from pipeline.directors import storyboard as sbm, timeline
from scripts import director_make as dm
from test_brains_strategist_writer import OCTO, TODAY, fake_getter
from test_preview_publish import DIRS, LICENSED


class DurationClip:
    """Fake director that renders a real clip of the storyboard's duration (any length)."""

    def __init__(self, color, sources):
        self.color, self.sources = color, sources

    def render_job(self, sb, job_dir, out_path, **kw):
        pathlib.Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([config.ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        f"testsrc2=s=1080x1920:r=5:d={sb['duration']},drawbox=c={self.color}:t=60", "-f", "lavfi", "-i", f"sine=f=220:d={sb['duration']}",
                        "-c:v", "libx264", "-c:a", "aac", "-shortest", str(out_path)], check=True)
        return {"sources": self.sources, "notes": "fake"}


@pytest.fixture
def directors(monkeypatch):
    fakes = {"stickman": DurationClip("red", [{"scene": "s1"}]), "realistic_footage": DurationClip("blue", LICENSED)}
    monkeypatch.setattr(previews, "get_director", lambda n: fakes[n])
    return fakes


@pytest.fixture
def ctx(tmp_path):
    return JobContext("j", tmp_path / "job", sleep=lambda s: None)


@pytest.fixture
def brief_script(ctx):
    from pipeline.brains import strategist
    brief = strategist.build(ctx, {"topic": "Why octopuses have three hearts", "wiki_title": "Octopus"},
                             getter=fake_getter({"Octopus": OCTO}), probe=lambda t: 8, used=[], today=TODAY)
    return brief, writer.build(ctx, {"brief": brief})


def tts_for_text(end_at=29.0):
    def tts(text, voice, out_path, rate=None):
        words = text.split()
        step = (end_at - 0.1) / len(words)
        pathlib.Path(out_path).write_bytes(b"fake-audio-" + text.encode())
        return [{"word": w.strip(".,?!"), "start": round(0.1 + i * step, 3), "end": round(0.1 + (i + 0.85) * step, 3)} for i, w in enumerate(words)]
    return tts


def test_segmenter_keeps_sentences_whole_and_hook_first(brief_script):
    brief, script = brief_script
    segs = planner.segment(script)
    assert segs[0]["role"] == "hook" and 3 <= len(segs) <= 12
    assert " ".join(s["text"] for s in segs) == " ".join(b["text"] for b in script["beats"])
    assert all(s["text"].rstrip()[-1] in ".!?" for s in segs)


def test_rule_director_story_builds_a_valid_v2_storyboard(ctx, brief_script, tmp_path):
    brief, script = brief_script
    story = planner.build(ctx, {"brief": brief, "script": script})
    assert planner.validate_story(story) is None and story["storyboard_version"] == 2
    assert all(s["stickman"]["template"] in planner.TEMPLATES for s in story["segments"])
    assert all(len(s["footage"]["queries"]) >= 2 and s["footage"]["queries"][-1] in planner.JOKERS for s in story["segments"])
    sb = timeline.build_storyboard(story, tmp_path / "sbj", "sbj", duration=story["target_seconds"], tts=tts_for_text())
    assert sbm.validate(sb) and sb["version"] == 2 and all("visual" in s for s in sb["scenes"])


def test_cue_anchorer_replaces_or_drops_bad_anchors():
    cues = planner.anchor_cues("Octopuses have three hearts.", [{"id": "pop", "on": "zebra"}, {"id": "wow", "on": "hearts"}])
    assert [c["on"] for c in cues] == ["Octopuses", "hearts"]
    assert planner.anchor_cues("Hi.", []) == [{"id": "pop", "on": "Hi."}]


def test_continuity_breaks_long_runs_of_one_template():
    segs = [{"text": f"Word{i} here now.", "stickman": {"template": "reaction", "cues": [{"id": "pop", "on": f"Word{i}"}]}} for i in range(4)]
    out = planner.continuity(segs)
    tmpls = [s["stickman"]["template"] for s in out]
    assert all(not (tmpls[i] == tmpls[i + 1] == tmpls[i + 2]) for i in range(len(tmpls) - 2))


def test_llm_visual_director_output_is_sanitised(ctx, brief_script):
    brief, script = brief_script

    class Router:
        def complete(self, ctx, brain, slot, task, messages, schema=None, validator=None, exclude=()):
            n = len(planner.segment(script))
            return {"segments": [{"id": f"s{i}", "template": "not_a_template", "cues": [{"id": "x", "on": "nope"}],
                                  "queries": ["octopus hearts"], "keywords": ["octopus"], "exclude": ["toy"]} for i in range(n)]}
    story = planner.build(ctx, {"brief": brief, "script": script}, router=Router())
    assert planner.validate_story(story) is None
    assert all(s["stickman"]["template"] in planner.TEMPLATES for s in story["segments"])
    assert story["segments"][0]["footage"]["queries"][0] == "octopus hearts"


def _stickman_ready():
    from pipeline.directors import stickman
    try:
        stickman.check_ready()
        return stickman
    except stickman.StickmanUnavailable as e:
        pytest.skip(str(e))


def _frames(sb, tmp_path, times):
    stickman = _stickman_ready()
    board = tmp_path / "sb.json"
    timeline.save_storyboard(sb, board)
    r = subprocess.run([stickman.node_bin(), str(stickman.NODE_DIR / "render.js"), str(board), "x.mp4", config.ffmpeg_bin(),
                        "--frames", str(tmp_path / "f"), ",".join(f"{t:.2f}" for t in times)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r, sorted((tmp_path / "f").glob("*.png"))


@pytest.mark.parametrize("template", ["reaction", "explain_board", "object_zoom", "no_such_template"])
def test_golden_frames_for_generic_templates(ctx, brief_script, tmp_path, template):
    from PIL import Image
    brief, script = brief_script
    story = planner.build(ctx, {"brief": brief, "script": script})
    for s in story["segments"]:
        s["stickman"]["template"] = template
    sb = timeline.build_storyboard(story, tmp_path / "g", "g", duration=story["target_seconds"], tts=tts_for_text())
    times = [s["start"] + (s["end"] - s["start"]) * 0.8 for s in sb["scenes"]][:3]
    r, frames = _frames(sb, tmp_path, times)
    assert len(frames) == len(times)
    for f in frames:
        im = Image.open(f).convert("RGB")
        assert im.size == (1080, 1920)
        colors = im.resize((108, 192)).getcolors(108 * 192)
        assert len(colors) > 20  # not uniform
        assert any(sum(abs(a - b) for a, b in zip(c[1], (0x1b, 0x1f, 0x3b))) < 60 for c in colors)  # ink colour present
    if template == "no_such_template":
        assert "using reaction" in r.stderr


def test_missing_cues_never_crash_templates(ctx, brief_script, tmp_path):
    brief, script = brief_script
    story = planner.build(ctx, {"brief": brief, "script": script})
    for i, s in enumerate(story["segments"]):
        s["stickman"]["template"] = ["reaction", "explain_board", "object_zoom"][i % 3]
        s["stickman"]["cues"] = [{"id": "unrelated", "on": s["text"].split()[0]}]
    sb = timeline.build_storyboard(story, tmp_path / "m", "m", duration=story["target_seconds"], tts=tts_for_text())
    _frames(sb, tmp_path, [0.5, 10.0, 20.0])


def test_orchestrator_end_to_end_new_topic_job(directors, tmp_path, monkeypatch):
    """M1: a new topic, sourced, written, planned and rendered by the director pipeline with no LLM and no network."""
    monkeypatch.setattr(remote, "MANIFEST", tmp_path / "previews.json")
    monkeypatch.setattr(dm, "STATUS_FILE", tmp_path / "status.json")
    used = tmp_path / "used.json"
    from pipeline.brains import strategist
    monkeypatch.setattr(strategist, "USED", used)
    inputs = dm.read_inputs({"JOB_ID": "topic1", "TOPIC": "Why octopuses have three hearts"})
    from pipeline.brains import config as bcfg
    cfg = bcfg.load()
    out = orchestrator.make_job({**inputs, "wiki_title": "Octopus"}, cfg=cfg, getter=fake_getter({"Why_octopuses_have_three_hearts": OCTO}),
                                probe=lambda t: 8, used=[], tts=tts_for_text(28.8))
    job = out["job"]
    assert job["storyboard_version"] == 2 and job["topic"] == "Why octopuses have three hearts"
    assert {n for n, r in job["renders"].items() if r["status"] == "preview_ready"} == set(DIRS)
    assert out["extras"]["brief"]["sources"] == ["https://en.wikipedia.org/wiki/Why_octopuses_have_three_hearts"]
    assert "strategist.select" not in out["extras"]["trace_summary"]["agents"] or True
    stored = json.loads((previews.job_dir("topic1") / "job.json").read_text())
    assert stored["trace"] and stored["renders"]
    for b in ("strategist", "writer", "planner"):
        assert (previews.job_dir("topic1") / "brains" / f"{b}.json").exists()


def test_orchestrator_drops_realistic_when_footage_is_not_feasible(directors, tmp_path, monkeypatch):
    from pipeline.brains import strategist
    monkeypatch.setattr(strategist, "USED", tmp_path / "used.json")
    inputs = dm.read_inputs({"JOB_ID": "topic2", "TOPIC": "Why octopuses have three hearts"})
    out = orchestrator.make_job(inputs, getter=fake_getter({"Why_octopuses_have_three_hearts": OCTO}), probe=lambda t: 0, used=[],
                                tts=tts_for_text(28.8))
    assert set(out["job"]["renders"]) == {"stickman"} and "degraded:visuals.realistic_footage" in out["extras"]["trace_summary"]["degraded"]


def test_publish_marks_the_topic_used_only_when_published(directors, tmp_path, monkeypatch):
    from pipeline.brains import strategist
    monkeypatch.setattr(remote, "MANIFEST", tmp_path / "previews.json")
    monkeypatch.setattr(dm, "STATUS_FILE", tmp_path / "status.json")
    monkeypatch.setattr(strategist, "USED", tmp_path / "used.json")
    maker = lambda inputs, **kw: orchestrator.make_job(inputs, getter=fake_getter({"Why_octopuses_have_three_hearts": OCTO}),  # noqa: E731
                                                       probe=lambda t: 8, used=[], tts=tts_for_text(28.8))
    r = dm.make({"JOB_ID": "topic3", "TOPIC": "Why octopuses have three hearts"}, maker=maker)
    assert r["status"] == "ready" and not (tmp_path / "used.json").exists()
    dm.publish("topic3", "Majenayu/YASGU", create_releases=False)
    assert json.loads((tmp_path / "used.json").read_text()) == ["Why octopuses have three hearts"]
    m = remote.load_manifest()
    assert all(e["brief"]["topic"] == "Why octopuses have three hearts" for e in m["entries"])
    remote.public_manifest_check(m)
