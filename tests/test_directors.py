"""Director, storyboard, preview-approval, dashboard and MCP regression tests. No network, no paid calls."""
import copy
import importlib.util
import json
import pathlib
import subprocess

import pytest

from pipeline import config, previews, queue
from pipeline.directors import realistic, stories, storyboard as sbm, timeline

ROOT = pathlib.Path(__file__).resolve().parents[1]
STORY = stories.PROCRASTINATION


def fake_tts(text, voice, out_path, rate=None):
    words = text.split()
    step = 18.6 / len(words)
    pathlib.Path(out_path).write_bytes(b"fake-audio-" + text.encode())
    return [{"word": w.strip(".,?!"), "start": round(0.1 + i * step, 3), "end": round(0.1 + (i + 0.85) * step, 3)}
            for i, w in enumerate(words)]


@pytest.fixture
def sb(tmp_path):
    return timeline.build_storyboard(STORY, tmp_path / "job", "t1", tts=fake_tts)


def make_video(path, color, seconds=20):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([config.ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"color=c={color}:s=1080x1920:r=5:d={seconds}", "-f", "lavfi", "-i",
                    f"sine=f=220:d={seconds}", "-c:v", "libx264", "-c:a", "aac", "-shortest", str(path)], check=True)


class FakeDirector:
    def __init__(self, color):
        self.color = color

    def render_job(self, sb, job_dir, out_path, **kw):
        make_video(pathlib.Path(out_path), self.color, sb["duration"])
        return {"sources": [{"scene": "s1"}], "notes": "fake"}


@pytest.fixture
def job(monkeypatch):
    fakes = {"stickman": FakeDirector("red"), "realistic_footage": FakeDirector("blue")}
    monkeypatch.setattr(previews, "get_director", lambda n: fakes[n])
    return previews.create_job(tts=fake_tts, job_id="job1")


# ---- storyboard ----

def test_storyboard_is_versioned_valid_and_stable(sb):
    assert sb["version"] == sbm.STORYBOARD_VERSION == 1
    assert sb["music"] is None and sb["duration"] == 20.0
    assert sb["canvas"] == {"width": 1080, "height": 1920, "fps": 30}
    assert sbm.storyboard_hash(sb) == sb["storyboard_hash"]
    changed = copy.deepcopy(sb)
    changed["captions"][0]["text"] = "different"
    assert sbm.storyboard_hash(changed) != sb["storyboard_hash"]


def test_unsupported_version_and_music_are_rejected(sb):
    bad = copy.deepcopy(sb); bad["version"] = 3  # 1 and 2 are supported (plan.md T-02)
    with pytest.raises(sbm.StoryboardError):
        sbm.validate(bad)
    bad = copy.deepcopy(sb); bad["music"] = {"file": "x.mp3"}
    with pytest.raises(sbm.StoryboardError):
        sbm.validate(bad)


def test_scenes_cover_timeline_and_cues_land_on_spoken_words(sb):
    assert sb["scenes"][0]["start"] == 0 and sb["scenes"][-1]["end"] == 20.0
    words = sb["narration"]["words"]
    starts = {w["word"].casefold(): w["start"] for w in words}
    for scene in sb["scenes"]:
        for cue in scene["stickman"]["cues"]:
            assert cue["t"] == starts[cue["on"].casefold()] or any(
                abs(cue["t"] - w["start"]) < 1e-6 for w in words if w["word"].casefold() == cue["on"].casefold())
            assert scene["start"] <= cue["t"] < scene["end"]


def test_captions_follow_word_timings_and_never_overlap(sb):
    words = sb["narration"]["words"]
    cues = sb["captions"]
    assert cues[0]["start"] == words[0]["start"]
    assert all(a["end"] <= b["start"] for a, b in zip(cues, cues[1:]))
    assert all(len(c["text"].split()) <= 3 for c in cues)
    assert " ".join(c["text"] for c in cues) == sb["narration"]["text"]


def test_narration_outside_target_is_refused(tmp_path):
    def slow(text, voice, out, rate=None):
        pathlib.Path(out).write_bytes(b"x")
        return [{"word": w, "start": i * 1.0, "end": i * 1.0 + 0.5} for i, w in enumerate(text.split())]
    with pytest.raises(RuntimeError):
        timeline.synthesize_narration("a b c d e f g h", "v", tmp_path / "unused.mp3", tts=slow)


def test_caption_files_are_identical_input_for_every_director(sb, tmp_path):
    a = timeline.write_caption_files(sb, tmp_path / "a")
    b = timeline.write_caption_files(sb, tmp_path / "b")
    assert sbm.sha256_file(a) == sbm.sha256_file(b)
    assert (tmp_path / "a" / "captions.srt").read_text() == (tmp_path / "b" / "captions.srt").read_text()


# ---- footage ----

def cand(pid, title, lic="CC0", h=1080, w=1920, url=None, creator="Ann", size=5_000_000):
    return {"page_id": pid, "title": title, "url": url or f"https://upload.wikimedia.org/x/{pid}.webm", "width": w,
            "height": h, "size": size, "mime": "video/webm", "creator": creator, "license": lic,
            "license_url": "https://creativecommons.org/licenses/by/4.0/" if lic.startswith("CC BY") else "",
            "restrictions": "", "page_url": f"https://commons.wikimedia.org/wiki/File:{pid}"}


def test_license_rules():
    ok = realistic.license_ok
    assert ok("CC0", "", "", "") and ok("Public domain", "", "", "")
    assert ok("CC BY 4.0", "Ann", "https://creativecommons.org/licenses/by/4.0/", "https://page")
    assert not ok("CC BY-SA 4.0", "Ann", "https://creativecommons.org/licenses/by-sa/4.0/", "https://page")
    assert not ok("CC BY 4.0", "", "https://creativecommons.org/licenses/by/4.0/", "https://page")
    assert not ok("All rights reserved", "Ann", "", "https://page")


def test_missing_footage_is_an_explicit_error(sb, tmp_path):
    with pytest.raises(realistic.MissingFootageError) as err:
        realistic.select_footage(sb, tmp_path, search=lambda q: [])
    assert {m["scene"] for m in err.value.missing} == {s["id"] for s in sb["scenes"]}
    assert "s1" in str(err.value)


def test_unlicensed_unrelated_and_low_resolution_clips_are_not_used(sb, tmp_path):
    pool = [cand(1, "brain scan", lic="CC BY-SA 4.0"), cand(2, "cat video"), cand(3, "brain low", h=480)]
    with pytest.raises(realistic.MissingFootageError):
        realistic.select_footage(sb, tmp_path, search=lambda q: pool, fetch=lambda u, d: _write(d, u))


def _write(dest, content):
    dest = pathlib.Path(dest); dest.parent.mkdir(parents=True, exist_ok=True); dest.write_bytes(str(content).encode()); return dest


def _two_scenes(sb):
    two = copy.deepcopy(sb)
    two["scenes"] = two["scenes"][:2]
    for s in two["scenes"]:
        s["footage"] = {"queries": ["q"], "keywords": ["brain"], "exclude": []}
    return two


def test_a_clip_is_never_reused_across_scenes(sb, tmp_path):
    pool = [cand(1, "brain a"), cand(2, "brain b")]
    chosen = realistic.select_footage(_two_scenes(sb), tmp_path, search=lambda q: pool, fetch=lambda u, d: _write(d, u))
    ids = [c["page_id"] for _, c, _, _, _ in chosen]
    assert sorted(ids) == [1, 2]
    assert all(c["license"] and c["page_url"] and digest for _, c, _, _, digest in chosen)


def test_identical_files_under_different_pages_are_deduplicated(sb, tmp_path):
    pool = [cand(1, "brain a"), cand(2, "brain b")]
    with pytest.raises(realistic.MissingFootageError) as err:
        realistic.select_footage(_two_scenes(sb), tmp_path, search=lambda q: pool, fetch=lambda u, d: _write(d, "same bytes"))
    assert [m["scene"] for m in err.value.missing] == ["s2"]


# ---- preview jobs and approval ----

def test_preview_job_shares_narration_and_captions_and_is_not_production(job):
    assert job["production"] is False and job["published"] is False and job["music"] is None
    assert set(job["renders"]) == {"stickman", "realistic_footage"}
    shas = {r["sha256"] for r in job["renders"].values()}
    assert len(shas) == 2  # two different videos, one shared narration/caption hash on the job
    for r in job["renders"].values():
        assert (r["width"], r["height"]) == (1080, 1920) and abs(r["duration"] - 20.0) < 0.15
    assert job["narration_sha256"] and job["captions_sha256"]
    assert not queue.FILE.exists()  # the production queue is untouched


def test_approval_is_bound_to_the_exact_video(job):
    sha = job["renders"]["stickman"]["sha256"]
    with pytest.raises(previews.ApprovalError):
        previews.approve("job1", "stickman", "0" * 64)
    with pytest.raises(previews.ApprovalError):
        previews.approve("job1", "stickman", job["renders"]["realistic_footage"]["sha256"])
    previews.approve("job1", "stickman", sha)
    assert previews.approval_is_valid("job1", "stickman", sha)
    assert not previews.approval_is_valid("job1", "realistic_footage", sha)
    assert not queue.FILE.exists()


def test_approval_breaks_when_video_or_storyboard_changes(job):
    sha = job["renders"]["stickman"]["sha256"]
    previews.approve("job1", "stickman", sha)
    video = previews.video_file("job1", "stickman")
    video.write_bytes(video.read_bytes() + b"x")
    assert not previews.approval_is_valid("job1", "stickman", sha)
    with pytest.raises(previews.ApprovalError):
        previews.approve("job1", "stickman", sha)


def test_storyboard_change_blocks_approval(job):
    d = previews.job_dir("job1")
    board = json.loads((d / "storyboard.json").read_text())
    board["captions"][0]["text"] = "edited"
    (d / "storyboard.json").write_text(json.dumps(board))
    with pytest.raises(previews.ApprovalError):
        previews.approve("job1", "stickman", job["renders"]["stickman"]["sha256"])


def test_failed_director_is_reported_without_hiding_the_other(monkeypatch):
    class Boom:
        def render_job(self, *a, **k):
            raise realistic.MissingFootageError([{"scene": "s3", "queries": ["x"]}])
    fakes = {"stickman": FakeDirector("red"), "realistic_footage": Boom()}
    monkeypatch.setattr(previews, "get_director", lambda n: fakes[n])
    j = previews.create_job(tts=fake_tts, job_id="job2")
    assert j["renders"]["stickman"]["status"] == "preview_ready"
    assert j["renders"]["realistic_footage"]["status"] == "failed"
    assert "s3" in j["renders"]["realistic_footage"]["error"]
    with pytest.raises(previews.ApprovalError):
        previews.approve("job2", "realistic_footage", "x")


def test_unknown_director_and_job_id_are_rejected():
    with pytest.raises(previews.PreviewError):
        previews.create_job(directors=["anime"], tts=fake_tts)
    with pytest.raises(previews.PreviewError):
        previews.job_dir("../escape")


# ---- dashboard + MCP ----

def test_dashboard_preview_endpoints_are_private_and_review_only(job, monkeypatch):
    """The preview API now needs the owner session (details in tests/test_preview_publish.py)."""
    from fastapi.testclient import TestClient
    import dashboard.app as app_mod
    monkeypatch.setenv("YASGU_OWNER_TOKEN", "o" * 32)
    c = TestClient(app_mod.app)
    assert c.get("/api/previews").status_code == 401
    assert c.get("/previews/job1/stickman.mp4").status_code in (404, 405)
    assert c.post("/api/previews/job1/stickman/approve", json={"sha256": "x"}).status_code in (404, 405)  # no unauthenticated approve
    s = c.post("/api/auth/login", json={"token": "o" * 32}).json()
    h = {"Authorization": "Bearer " + s["session"], "X-CSRF-Token": s["csrf"]}
    listing = c.get("/api/previews", headers=h).json()["jobs"]
    assert listing[0]["job_id"] == "job1" and "sources" not in listing[0]["renders"]["stickman"]
    assert c.get("/api/state").status_code == 200  # existing flow still works
    assert not queue.FILE.exists()  # reviewing never touches the production queue

def _load_mcp():
    spec = importlib.util.spec_from_file_location("yasgu_tools_t", ROOT / "mcp" / "yasgu_tools.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_mcp_tools_added_and_existing_tools_kept(job):
    mod = _load_mcp()
    names = [t.__name__ for t in mod.TOOLS]
    for old in ("search_stock_video", "make_voice", "make_captions", "render_video", "queue_for_approval",
                "budget", "queue_list", "upload_approved", "sync_views", "kill_switch", "niche_views"):
        assert old in names
    assert {"create_preview_job", "list_preview_jobs", "approve_preview"} <= set(names)
    sha = job["renders"]["realistic_footage"]["sha256"]
    assert mod.approve_preview("job1", "realistic_footage", sha)["renders"]["realistic_footage"]["status"] == "approved"
    assert mod.list_preview_jobs()[0]["job_id"] == "job1"


# ---- defaults preserved ----

def test_existing_defaults_unchanged():
    cfg = config.load()
    assert cfg["sources"][:4] == ["pexels", "pixabay", "coverr", "mixkit"]
    assert "directors" not in cfg and cfg["video"]["min_seconds"] == 45
    for module in ("produce", "render", "voice", "queue", "upload"):
        text = (ROOT / "pipeline" / f"{module}.py").read_text(encoding="utf-8")
        assert "pipeline.directors" not in text and "previews" not in text
    assert "edge-tts" in (ROOT / "requirements.txt").read_text()
    assert "edge" not in (ROOT / "directors" / "stickman" / "package.json").read_text().lower()


def test_no_publishing_code_in_director_modules():
    for p in list((ROOT / "pipeline" / "directors").glob("*.py")) + [ROOT / "pipeline" / "previews.py"]:
        text = p.read_text(encoding="utf-8")
        assert "upload_approved" not in text and "googleapiclient" not in text and "git push" not in text


# ---- stickman renderer smoke ----

def test_stickman_renderer_draws_every_scene(sb, tmp_path):
    from pipeline.directors import stickman
    try:
        stickman.check_ready()
    except stickman.StickmanUnavailable as e:
        pytest.skip(str(e))
    board = tmp_path / "sb.json"
    timeline.save_storyboard(sb, board)
    times = ",".join(f"{(s['start'] + s['end']) / 2:.2f}" for s in sb["scenes"])
    r = subprocess.run([stickman.node_bin(), str(stickman.NODE_DIR / "render.js"), str(board), "x.mp4",
                        config.ffmpeg_bin(), "--frames", str(tmp_path / "f"), times], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    frames = sorted((tmp_path / "f").glob("*.png"))
    assert len(frames) == len(sb["scenes"]) and all(f.stat().st_size > 20_000 for f in frames)
    assert len({sbm.sha256_file(f) for f in frames}) == len(frames)

