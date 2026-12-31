"""P3: Thumbnail (6.6), Packaging (6.7) and Critic (6.8) brains, and their hookup to publish, Pages media and upload.

No network, no real YouTube: the upload test uses a fake YouTube client that records thumbnails().set.
"""
import hashlib
import json
import pathlib
import shutil
import random

import pytest
import yaml
from PIL import Image

from pipeline import director_remote as remote, preview_media, previews, queue, upload
from pipeline.brains import critic, packaging, schemas, thumbnail as th
from pipeline.brains.core import JobContext
from scripts import director_make as dm
from test_brains_planner import brief_script, ctx, directors, tts_for_text  # noqa: F401
from test_brains_strategist_writer import OCTO, fake_getter

ROOT = pathlib.Path(__file__).resolve().parents[1]
GOOD = {"overlay_text": "THREE HEARTS", "emotion": "surprised", "focal": "octopus",
        "palette": {"bg": "#0b1020", "accent": "#ffb000", "text": "#ffffff"}, "layout": "subject_right"}


def frame(color=(40, 120, 200)):
    im = Image.new("RGB", (1080, 1920), color)
    from PIL import ImageDraw
    d = ImageDraw.Draw(im)
    d.ellipse([300, 600, 780, 1080], fill=(250, 250, 250), outline=(20, 20, 40), width=20)
    return im


def _tesseract():
    try:
        import pytesseract
        pytesseract.get_tesseract_version()
        return True
    except Exception:  # noqa: BLE001
        return False


# ---------------- thumbnail: acceptance tests of plan.md 6.6 ----------------

def test_bad_variant_fails_contrast_and_text_size():
    bad = dict(GOOD, palette={"bg": "#808080", "accent": "#808080", "text": "#8a8a8a"})
    img, info = th.compose(Image.effect_noise((1080, 1920), 90).convert("RGB"), bad, "en", th.H_SIZE, panel=False, font_scale=0.25)
    scores, _ = th.judge(img, info, bad["overlay_text"], ocr_fn=None)
    assert scores["contrast"] < th.MIN_CONTRAST and scores["text_height_pct"] < th.MIN_TEXT_PCT
    assert not scores["legible_small"] and not th.passes(scores)


def test_good_variant_passes_and_is_exactly_1280x720_under_2_mb(tmp_path):
    img, info = th.compose(frame(), GOOD, "en", th.H_SIZE)
    assert img.size == (1280, 720)
    scores, _ = th.judge(img, info, GOOD["overlay_text"], ocr_fn=None)
    assert th.passes(scores), scores
    p = th.save_jpeg(img, tmp_path / "t.jpg")
    assert Image.open(p).size == (1280, 720) and p.stat().st_size <= th.MAX_BYTES
    v, _ = th.compose(frame(), GOOD, "en", th.V_SIZE)
    assert v.size == (1080, 1920)


def test_save_jpeg_lowers_quality_to_stay_under_the_limit(tmp_path):
    noisy = Image.effect_noise((1280, 720), 120).convert("RGB")
    p = th.save_jpeg(noisy, tmp_path / "n.jpg", max_bytes=500_000)
    assert p.stat().st_size <= 500_000
    with pytest.raises(ValueError):
        th.save_jpeg(noisy, tmp_path / "x.jpg", max_bytes=2_000)


@pytest.mark.skipif(not _tesseract(), reason="pytesseract/tesseract not installed (CI installs them)")
def test_ocr_recovers_the_overlay_text_on_a_good_variant_at_168x94():
    img, info = th.compose(frame(), GOOD, "en", th.H_SIZE)
    read = th.ocr(img)
    assert read is not None and th.text_recovered(GOOD["overlay_text"], read), read
    scores, used = th.judge(img, info, GOOD["overlay_text"])
    assert used and scores["legible_small"]


def test_without_ocr_legibility_falls_back_to_size_and_contrast():
    img, info = th.compose(frame(), GOOD, "en", th.H_SIZE)
    scores, used = th.judge(img, info, GOOD["overlay_text"], ocr_fn=lambda im: None)
    assert not used and scores["legible_small"]
    assert th.text_recovered("THREE HEARTS", "THREE HEARTS\n") and not th.text_recovered("THREE HEARTS", "TREE")


def test_hindi_text_renders_with_the_devanagari_font():
    assert th.font_file("hi").endswith("NotoSansDevanagari-Bold.ttf")
    hi = dict(GOOD, overlay_text="à¤¤à¥€à¤¨ à¤¦à¤¿à¤²")
    img, info = th.compose(Image.new("RGB", (1080, 1920), (0, 0, 0)), hi, "hi", th.H_SIZE)
    box = img.crop(info["text_box"]).convert("L")
    assert sum(1 for p in box.tobytes() if p > 200) > 2000  # white glyph pixels, not tofu boxes or nothing
    assert info["glyph_h"] / 720 * 100 >= th.MIN_TEXT_PCT


def test_contrast_ratio_matches_wcag():
    assert round(th.contrast_ratio((255, 255, 255), (0, 0, 0)), 1) == 21.0
    assert th.contrast_ratio((119, 119, 119), (255, 255, 255)) == pytest.approx(4.48, abs=0.02)


def test_rule_concept_is_short_has_a_number_and_never_repeats_the_title(brief_script):
    brief, script = brief_script
    c = th.rule_concept(brief, script, title="Three Hearts", rng=random.Random(1))
    assert 1 <= len(c["overlay_text"].split()) <= 4 and len(c["overlay_text"]) <= 22
    assert c["overlay_text"].casefold() != "three hearts"
    assert not schemas.validate("thumbnails", {"concept": c, "variants": [{"id": "a", "file": "a.jpg", "vertical": "b.jpg",
                                                                           "sha256": "0" * 64, "scores": {"contrast": 5, "text_height_pct": 9,
                                                                                                          "legible_small": True, "clutter": 0.1}}],
                                                "chosen": "a", "chosen_by": "judge"})


class FakeRouter:
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def complete(self, ctx, brain, slot, task, messages, schema=None, validator=None, exclude=()):
        self.calls.append((brain, slot, messages))
        reply = self.replies.pop(0)
        if validator and validator(reply):
            from pipeline.brains.core import AgentError
            raise AgentError("invalid", validator(reply))
        return reply

    def complete_judge(self, ctx, brain, slot, messages, schema=None, validator=None, avoid=None):
        return self.complete(ctx, brain, slot, "judge", messages, schema, validator)

    def winner(self, ctx, brain, slot):
        return None


def test_llm_concept_that_repeats_the_title_falls_back_to_rule_concept(ctx, brief_script):
    brief, script = brief_script
    r = FakeRouter([{"concepts": [{"overlay_text": script["title_working"][:22]}], "best": 0}] * 2)
    title = script["title_working"][:22]
    c = th.concept(ctx, brief, script, router=r, title=title)
    assert c["overlay_text"].casefold() != th.clean_text(title).casefold()
    assert any(t["agent"] == "rule_concept" and t["status"] == "ok" for t in ctx.trace)
    good = FakeRouter([{"concepts": [{"overlay_text": "Hearts x3", "emotion": "wow", "focal": "octopus"}], "best": 0}])
    assert th.concept(JobContext("k", ctx.job_dir), brief, script, router=good, title=title)["overlay_text"] == "HEARTS X3"


def test_frame_scout_skips_cuts_and_ends():
    frames = [(round(i * 0.25, 2), Image.new("L", (54, 96), (i * 7) % 255)) for i in range(40)]
    times = th.scout(frames, 10.0, boundaries=[3.0, 6.0], top=3)
    assert times and all(0.3 <= t <= 9.7 and abs(t - 3.0) >= 0.3 and abs(t - 6.0) >= 0.3 for t in times)
    assert all(abs(a - b) >= 1.0 for i, a in enumerate(times) for b in times[i + 1:])


# ---------------- a real (fake-director) job ----------------

@pytest.fixture(scope="module")
def _built(tmp_path_factory):
    """Build one full brains job per module (no LLM, no network; the critic measures with a clean fake)."""
    from pipeline import budget, config, topic_rules
    from pipeline.brains import orchestrator, strategist
    from test_brains_planner import DurationClip
    from test_preview_publish import LICENSED
    base = tmp_path_factory.mktemp("p3build")
    with pytest.MonkeyPatch.context() as mp:
        for mod, attr, name in ((queue, "FILE", "queue.json"), (queue, "VIEWS_FILE", "views.json"), (budget, "FILE", "budget.json"),
                                (budget, "KILL_FILE", "kill.json"), (config, "LOGS_DIR", "logs"), (config, "OUTPUT_DIR", "output"),
                                (topic_rules, "USED", "used_topics.json"), (strategist, "USED", "used.json")):
            mp.setattr(mod, attr, base / name)
        fakes = {"stickman": DurationClip("red", [{"scene": "s1"}]), "realistic_footage": DurationClip("blue", LICENSED)}
        mp.setattr(previews, "get_director", lambda n: fakes[n])
        mp.setattr(critic, "measure", lambda v: {"lufs": -14.0, "black": [], "freeze": []})
        mp.setattr(th, "hero_frame", lambda sb, palette, work: frame((255, 176, 0)))
        maker = lambda inputs, **kw: orchestrator.make_job(inputs, getter=fake_getter({"Why_octopuses_have_three_hearts": OCTO}),  # noqa: E731
                                                           probe=lambda t: 8, used=[], tts=tts_for_text(28.8))
        r = dm.make({"JOB_ID": "p3job", "TOPIC": "Why octopuses have three hearts"}, maker=maker)
        assert r["status"] == "ready"
        return base / "output" / "previews" / "p3job"


@pytest.fixture
def made(_built, tmp_path, monkeypatch):
    from pipeline.brains import strategist
    monkeypatch.setattr(remote, "MANIFEST", tmp_path / "previews.json")
    monkeypatch.setattr(dm, "STATUS_FILE", tmp_path / "status.json")
    monkeypatch.setattr(strategist, "USED", tmp_path / "used.json")
    shutil.copytree(_built, previews.job_dir("p3job"))
    return "p3job"


def test_job_has_thumbnails_packaging_and_qa_and_publishes_them_safely(made):
    d = previews.job_dir(made)
    thumbs = th.load(d)
    assert set(thumbs) == {"stickman", "realistic_footage"}
    for name, art in thumbs.items():
        assert not schemas.validate("thumbnails", {k: v for k, v in art.items() if k != "video_sha256"})
        assert art["chosen_by"] == "judge" and 1 <= len(art["variants"]) <= 3
        for v in art["variants"]:
            f = d / name / v["file"]
            assert Image.open(f).size == (1280, 720) and f.stat().st_size <= th.MAX_BYTES
            assert hashlib.sha256(f.read_bytes()).hexdigest() == v["sha256"]
            assert Image.open(d / name / v["vertical"]).size == (1080, 1920)
    pack = packaging.load(d)
    assert pack and pack["title"].endswith("#Shorts") and packaging.DISCLOSURE in pack["description"]
    assert pack["thumbnail_text"] == thumbs["stickman"]["concept"]["overlay_text"]
    qa = critic.load(d)
    assert qa["stickman"]["verdict"] == "pass", qa
    dm.publish(made, "Majenayu/YASGU", create_releases=False)
    m = remote.load_manifest()
    remote.public_manifest_check(m)
    text = json.dumps(m)
    assert "_thumbs" not in text and "output" not in text and ".jpg" not in text
    for e in m["entries"]:
        assert e["meta"]["title"] == pack["title"]
        assert e["thumbnails"]["chosen"] in {v["id"] for v in e["thumbnails"]["variants"]}
        assert e["qa"]["verdict"] in ("pass", "needs_attention")


def test_regenerated_video_does_not_inherit_old_thumbnails(made):
    d = previews.job_dir(made)
    r = previews.get_job(made)["renders"]["stickman"]
    assert th.for_render(d, "stickman", r["sha256"]) and th.for_render(d, "stickman", "f" * 64) is None
    assert critic.for_render(d, "stickman", "f" * 64) is None


class FakeYT:
    """Fake YouTube client: records insert and thumbnails().set; never touches the network."""

    def __init__(self):
        self.calls = []

    def videos(self):
        yt = self

        class Req:
            resumable_progress = 0

            def next_chunk(self):
                return None, {"id": "YTFAKE"}

        class Videos:
            def insert(self, **kw):
                yt.calls.append(("insert", kw))
                return Req()

            def list(self, **kw):
                raise AssertionError("no lookups expected")
        return Videos()

    def thumbnails(self):
        yt = self

        class Exec:
            def execute(self):
                return {}

        class Thumbs:
            def set(self, videoId, media_body):
                yt.calls.append(("thumbnail", {"videoId": videoId, "file": media_body._filename}))
                return Exec()
        return Thumbs()


def _publish_and_download(made, tmp_path, director):
    dm.publish(made, "Majenayu/YASGU", create_releases=False)
    e = remote.find_entry(remote.load_manifest(), made, director)
    dest = tmp_path / "dl" / director / "preview.mp4"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(previews.video_file(made, director), dest)
    return e, dest


def _fake_download(made, director):
    def dl(tag, dest, repo=None, name="preview.mp4"):
        vid = name[len("thumb_"):-len(".jpg")]
        art = th.load(previews.job_dir(made))[director]
        v = next(x for x in art["variants"] if x["id"] == vid)
        shutil.copyfile(previews.job_dir(made) / director / v["file"], dest)
        return dest
    return dl


def test_chosen_thumbnail_reaches_thumbnails_set_in_a_dry_run_upload(made, tmp_path, monkeypatch):
    """T-15 DoD: approve -> queue item carries thumbnail_path -> upload.upload_video calls thumbnails().set."""
    from scripts import director_review
    fake = FakeYT()
    monkeypatch.setattr(upload, "_youtube_service", lambda client_secret=None: fake)
    e, dest = _publish_and_download(made, tmp_path, "stickman")
    remote.choose_thumbnail(made, "stickman", e["sha256"], e["thumbnails"]["variants"][-1]["id"])
    chosen = remote.chosen_thumbnail(remote.find_entry(remote.load_manifest(), made, "stickman"))
    thumb = director_review.fetch_thumbnail(made, "stickman", e["asset_tag"], dest.parent, download=_fake_download(made, "stickman"))
    assert thumb and hashlib.sha256(pathlib.Path(thumb).read_bytes()).hexdigest() == chosen["sha256"]
    item, appr = remote.prepare_upload(made, "stickman", e["sha256"], True, "Edge TTS terms", dest, "run-1", thumbnail_file=thumb)
    assert queue.get(item)["thumbnail_path"]
    out = remote.finish_upload(item, appr)
    assert out["status"] == "uploaded"
    kinds = [k for k, _ in fake.calls]
    assert kinds == ["insert", "thumbnail"]
    assert hashlib.sha256(pathlib.Path(fake.calls[1][1]["file"]).read_bytes()).hexdigest() == chosen["sha256"]


def test_thumbnail_with_the_wrong_hash_is_dropped_and_the_video_still_uploads(made, tmp_path, monkeypatch):
    fake = FakeYT()
    monkeypatch.setattr(upload, "_youtube_service", lambda client_secret=None: fake)
    e, dest = _publish_and_download(made, tmp_path, "stickman")
    wrong = tmp_path / "wrong.jpg"
    frame().save(wrong, "JPEG")
    item, appr = remote.prepare_upload(made, "stickman", e["sha256"], True, "Edge TTS terms", dest, "run-2", thumbnail_file=wrong)
    assert not queue.get(item).get("thumbnail_path")
    remote.finish_upload(item, appr)
    assert [k for k, _ in fake.calls] == ["insert"]


def test_fetch_thumbnail_failure_never_blocks(made, tmp_path):
    from scripts import director_review
    dm.publish(made, "Majenayu/YASGU", create_releases=False)

    def boom(*a, **k):
        raise RuntimeError("gh down")
    assert director_review.fetch_thumbnail(made, "stickman", "t", tmp_path, download=boom) is None
    assert director_review.fetch_thumbnail("nojob", "stickman", "t", tmp_path, download=boom) is None


def test_owner_thumbnail_choice_is_checked(made, tmp_path):
    from scripts import director_thumbnail
    dm.publish(made, "Majenayu/YASGU", create_releases=False)
    e = remote.find_entry(remote.load_manifest(), made, "realistic_footage")
    vid = e["thumbnails"]["variants"][0]["id"]
    env = {"JOB_ID": made, "DIRECTOR": "realistic_footage", "VIDEO_SHA256": e["sha256"], "VARIANT": vid}
    assert director_thumbnail.main(env) == 0
    t = remote.find_entry(remote.load_manifest(), made, "realistic_footage")["thumbnails"]
    assert (t["chosen"], t["chosen_by"]) == (vid, "owner")
    assert director_thumbnail.main({**env, "VIDEO_SHA256": "0" * 64}) == 1
    assert director_thumbnail.main({**env, "VARIANT": "z"}) == 1
    with pytest.raises(remote.RemoteError):
        remote.download_asset("tag", tmp_path / "x", name="../../etc/passwd")


def test_pages_media_encrypts_thumbnails_by_their_own_hash(made, tmp_path):
    dm.publish(made, "Majenayu/YASGU", create_releases=False)
    m = remote.load_manifest()
    key = preview_media.parse_key(preview_media.new_key())
    jd = previews.job_dir(made)

    def fetch(e, dest):
        shutil.copyfile(previews.video_file(made, e["director"]), dest)

    def fetch_thumb(e, vid, dest):
        v = next(x for x in th.load(jd)[e["director"]]["variants"] if x["id"] == vid)
        shutil.copyfile(jd / e["director"] / v["file"], dest)
    done = preview_media.build(m, tmp_path / "media", key, fetch, fetch_thumb)
    for e in m["entries"]:
        for v in e["thumbnails"]["variants"]:
            blob = (tmp_path / "media" / done[v["sha256"]]).read_bytes()
            assert preview_media.decrypt(blob, v["sha256"], key)[:3] == b"\xff\xd8\xff"  # a JPEG


def test_thumbnail_workflow_is_owner_only_and_env_only():
    wf = yaml.safe_load((ROOT / ".github/workflows/director-thumbnail.yml").read_text(encoding="utf-8"))
    job = wf["jobs"]["choose"]
    assert "github.repository_owner" in job["if"] and "refs/heads/main" in job["if"]
    assert wf["concurrency"]["group"] == "yasgu-state"
    runs = " ".join(s.get("run", "") for s in job["steps"])
    assert "${{" not in runs and job["env"]["VARIANT"] == "${{ inputs.variant }}"


# ---------------- packaging ----------------

def test_packaging_title_description_and_tags(ctx, brief_script):
    brief, script = brief_script
    pack = packaging.build(ctx, brief, script, cfg={"packaging": {"shorts_suffix": True, "max_title_chars": 60}})
    assert not schemas.validate("packaging", pack)
    assert pack["title"].endswith(" #Shorts") and len(pack["title"]) <= 60 + 8
    desc = pack["description"]
    assert desc.split("\n")[0] == script["beats"][0]["text"]
    assert "Sources:" in desc and brief["facts"][0]["source_url"] in desc and packaging.DISCLOSURE in desc
    assert len(pack["hashtags"]) <= 3 and 4 <= len(pack["tags"]) <= 10
    assert pack["made_for_kids"] is False and set(packaging.META_KEYS) <= set(pack)


def test_llm_titles_are_filtered_and_judged(ctx, brief_script):
    brief, script = brief_script
    r = FakeRouter([{"titles": ["YOU WON'T BELIEVE THIS", "An octopus runs on three hearts", "x" * 90]}, {"best": 0}])
    pack = packaging.build(ctx, brief, script, router=r, cfg={"packaging": {"shorts_suffix": False}})
    assert pack["title"] == "An octopus runs on three hearts"
    assert "YOU WON'T BELIEVE THIS" not in pack["title_candidates"]
    assert packaging.title_problems("BIG NEWS TODAY FOLKS") and packaging.title_problems("Shocking octopus fact")


def test_compliance_flags_advice_and_language_mismatch(ctx, brief_script):
    brief, script = brief_script
    pack = packaging.build(ctx, brief, script)
    bad = dict(pack, description=pack["description"] + " Guaranteed results. This cures anxiety.")
    probs = packaging.compliance(bad, script, "en")
    assert "claims of guaranteed results" in probs and "medical advice phrasing" in probs
    assert packaging.compliance(pack, script, "hi")


def test_draft_uses_packaging_and_falls_back_for_old_jobs(made):
    from pipeline import preview_publish as pub
    from scripts import director_publish
    pack = packaging.load(previews.job_dir(made))
    entries = {e["director"]: e for e in director_publish.build_entries(made, "Majenayu/YASGU")}
    assert entries["stickman"]["meta"]["title"] == pack["title"]
    assert "original animated illustrations" in entries["stickman"]["meta"]["description"]
    assert "Footage credits:" in entries["realistic_footage"]["meta"]["description"]
    (previews.job_dir(made) / "brains" / "packaging.json").unlink()
    job, render, sb = pub._load(made, "stickman")
    meta, _ = pub._draft(job, "stickman", render, sb)
    assert meta["title"] == f"{job['topic']} #Shorts"[:100]


# ---------------- critic ----------------

def _sb():
    return {"narration": {"words": [{"word": "one", "start": 0.1, "end": 0.4}, {"word": "two", "start": 5.0, "end": 5.3}]},
            "captions": [{"start": 0.0, "end": 1.0, "text": "one"}]}


def test_tech_inspector_findings():
    f, retry = critic.tech_inspector("realistic_footage", {"sources": [{"page_url": "https://a"}, {"page_url": "https://a"}]}, _sb(),
                                     {"lufs": -25.0, "black": [1.0], "freeze": [4.0]})
    text = " ".join(f)
    assert retry and "loudness" in text and "black" in text and "frozen" in text and "no caption" in text and "twice" in text
    assert critic.caption_gaps(_sb()) == ["two"]


def test_rights_auditor_checks_credits_and_reuse():
    bad = {"sources": [{"source": "pixabay", "title": "Sea", "license": "Mystery licence", "page_url": "https://p", "clip_key": "k"},
                       {"source": "pixabay", "title": "", "license": "", "page_url": "http://x"}]}
    f = critic.rights_auditor("realistic_footage", bad, recent=lambda k: ["d"] * 4)
    assert any("allowlist" in x for x in f) and any("incomplete" in x for x in f)
    good = {"sources": [{"source": "wikimedia_commons", "title": "Sea", "creator": "Ann", "license": "CC0", "license_url": "",
                         "page_url": "https://commons.wikimedia.org/wiki/File:Sea.webm", "clip_key": "k"}]}
    assert critic.rights_auditor("realistic_footage", good, recent=lambda k: ["d"] * 4) == ["rights: clip used 4 times in 14 days"]
    assert critic.rights_auditor("stickman", bad) == []


def test_policy_auditor_word_lists(brief_script):
    _, script = brief_script
    s2 = json.loads(json.dumps(script))
    s2["beats"][0]["text"] = "Spider-Man would love this"
    assert any("copyrighted" in f for f in critic.policy_auditor(s2, None))
    assert critic.policy_auditor(script, None) == []


def test_critic_reroutes_visuals_then_passes(made, monkeypatch):
    """Failure injection: a frozen realistic video is re-rendered once, then passes; the reroute is in the trace."""
    from pipeline.brains import strategist, writer  # noqa: F401
    d = previews.job_dir(made)
    brief = json.loads((d / "brains" / "strategist.json").read_text())
    script = json.loads((d / "brains" / "writer.json").read_text())
    job = previews.get_job(made)
    ctx = JobContext(made, d)
    calls = {"n": 0}

    def measure(video):
        calls["n"] += 1
        frozen = "realistic_footage" in str(video) and calls["n"] <= 2
        return {"lufs": -14.0, "black": [], "freeze": [3.0] if frozen else []}
    reruns = []
    out = critic.after_render(ctx, job, brief=brief, script=script, measure_fn=measure,
                              rerun=lambda b, dr, why: reruns.append((b, dr)) or job)
    assert reruns == [("visuals", "realistic_footage")]
    assert out["qa"]["realistic_footage"]["verdict"] == "pass"
    assert any(t["slot"] == "reroute" for t in ctx.trace)


def test_critic_stops_after_two_reroutes_and_shows_findings(made):
    d = previews.job_dir(made)
    brief = json.loads((d / "brains" / "strategist.json").read_text())
    script = json.loads((d / "brains" / "writer.json").read_text())
    job = previews.get_job(made)
    ctx = JobContext(made, d)
    reruns = []
    out = critic.after_render(ctx, job, brief=brief, script=script,
                              measure_fn=lambda v: {"lufs": -14.0, "black": [], "freeze": [2.0]},
                              rerun=lambda b, dr, why: reruns.append(b) or job)
    assert reruns == ["visuals", "visuals"]
    assert out["qa"]["realistic_footage"]["verdict"] == "needs_attention"
    assert out["qa"]["stickman"]["verdict"] == "needs_attention"  # stickman re-renders are identical: no retry
    assert any("frozen" in f for f in out["qa"]["realistic_footage"]["findings"])
    assert "qa:realistic_footage:needs_attention" in ctx.flags
    stored = critic.load(d)
    assert not schemas.validate("qa_report", {k: v for k, v in stored["stickman"].items() if k != "video_sha256"})


def test_critic_unsupported_claim_from_llm_judge_blocks(made):
    d = previews.job_dir(made)
    brief = json.loads((d / "brains" / "strategist.json").read_text())
    script = json.loads((d / "brains" / "writer.json").read_text())
    r = FakeRouter([{"unsupported": ["Octopuses have nine hearts"]}])
    reports = critic.review(JobContext(made, d), previews.get_job(made), brief, script, router=r,
                            measure_fn=lambda v: {"lufs": -14.0, "black": [], "freeze": []})
    assert all(rep["verdict"] == "needs_attention" for rep in reports.values())
    assert any("unsupported claim" in f for f in reports["stickman"]["findings"])
