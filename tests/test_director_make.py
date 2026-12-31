"""T-04 web publish path: director_make make/publish, statuses, inputs, workflow shape. No network, no YouTube."""
import json
import pathlib

import pytest
import yaml

from pipeline import budget, director_remote as remote, previews
from scripts import director_make as dm
from test_preview_publish import DIRS, clips, directors, fake_tts  # noqa: F401

ROOT = pathlib.Path(__file__).resolve().parents[1]


@pytest.fixture
def paths(tmp_path, monkeypatch):
    monkeypatch.setattr(remote, "MANIFEST", tmp_path / "previews.json")
    monkeypatch.setattr(dm, "STATUS_FILE", tmp_path / "make_status.json")
    return tmp_path


def env(**kw):
    return {"JOB_ID": "web1", **kw}


def test_make_builds_a_job_and_publish_writes_a_public_safe_manifest(paths, directors):
    r = dm.make(env(), maker=dm.story_maker, tts=fake_tts)
    assert r["status"] == "ready" and sorted(r["ready"]) == sorted(DIRS)
    s = dm.publish("web1", "Majenayu/YASGU", create_releases=False)
    assert s["published"] and s["status"] == "ready"
    m = remote.load_manifest()
    assert {e["director"] for e in m["entries"] if e["job_id"] == "web1"} == set(DIRS)
    assert all(e["status"] == "awaiting_review" and e["mode"] == "new_video" for e in m["entries"])
    status = json.loads((paths / "make_status.json").read_text())
    assert status["last"]["job_id"] == "web1" and status["last"]["status"] == "ready"
    remote.public_manifest_check(m)


def test_make_resumes_a_finished_job(paths, directors):
    dm.make(env(), maker=dm.story_maker, tts=fake_tts)
    calls = []
    assert dm.make(env(), maker=lambda *a, **k: calls.append(1))["status"] == "ready" and not calls


def test_failed_renders_end_as_needs_attention_and_publish_nothing(paths, directors):
    directors["stickman"].render_job = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("renderer crashed"))
    directors["realistic_footage"].render_job = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no footage"))
    r = dm.make(env(), maker=dm.story_maker, tts=fake_tts)
    assert r["status"] == "needs_attention" and "renderer crashed" in r["reason"]
    s = dm.publish("web1", "Majenayu/YASGU", create_releases=False)
    assert s["published"] == [] and not remote.load_manifest()["entries"]
    assert "renderer crashed" in json.loads((paths / "make_status.json").read_text())["last"]["reason"]


def test_kill_switch_is_needs_attention_not_a_crash(paths, directors):
    budget.set_kill(True)
    r = dm.make(env(), maker=dm.story_maker, tts=fake_tts)
    assert r["status"] == "needs_attention" and "KillSwitchOn" in r["reason"]
    budget.set_kill(False)


def test_unexpected_error_is_status_error(paths):
    def boom(inputs, **kw):
        raise ZeroDivisionError("bug")
    assert dm.make(env(), maker=boom)["status"] == "error"


@pytest.mark.parametrize("bad", [{"JOB_ID": "../x"}, {"MODE": "delete"}, {"LANGUAGE": "fr"}, {"DIRECTORS": "anime"},
                                 {"MODE": "new_take"}, {"PARENT_JOB": "a b"}])
def test_inputs_are_validated(bad):
    with pytest.raises(dm.Refused):
        dm.read_inputs({"JOB_ID": "ok1", **bad})


def test_inputs_are_normalised():
    i = dm.read_inputs({"TOPIC": "  why   octopus  " + "x" * 100, "NICHE": "Facts!", "DIRECTORS": "stickman"})
    assert len(i["topic"]) <= 70 and i["niche"] == "facts" and i["directors"] == ["stickman"] and i["job_id"]


def test_main_exit_codes(paths, monkeypatch, directors):
    monkeypatch.setenv("JOB_ID", "web2")
    monkeypatch.setattr(dm, "default_maker", lambda inputs, **kw: {"job": {"renders": {"stickman": {"status": "failed", "error": "x"}}}})
    assert dm.main(["make"]) == 3
    assert dm.main(["bogus"]) == 1


def test_status_file_is_public_safe(paths):
    with pytest.raises(remote.RemoteError):
        dm.write_status({"job_id": "x", "preview_binding": {}})


def test_workflow_shape_is_safe():
    text = (ROOT / ".github/workflows/director-make.yml").read_text(encoding="utf-8")
    wf = yaml.safe_load(text)
    make, pub = wf["jobs"]["make"], wf["jobs"]["publish"]
    assert make["concurrency"]["group"] == "yasgu-make" and pub["concurrency"]["group"] == "yasgu-state"
    assert "vars.DIRECTOR_DAILY == 'true'" in make["if"] and "github.repository_owner" in make["if"]
    assert "refs/heads/main" in make["if"]
    assert "YOUTUBE" not in text and "director-review" not in text.split("# ")[0]
    for job in (make, pub):
        for step in job["steps"]:
            assert "${{ inputs." not in step.get("run", "")
            if str(step.get("uses", "")).startswith("actions/checkout"):
                assert step["with"]["ref"] == "${{ github.ref }}"
    deploy = yaml.safe_load((ROOT / ".github/workflows/deploy-pages.yml").read_text(encoding="utf-8"))
    assert "Director make (new video for review)" in deploy.get("on", deploy.get(True))["workflow_run"]["workflows"]
