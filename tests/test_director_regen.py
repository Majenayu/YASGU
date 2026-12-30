"""Regenerate one director from Pages, the standing rights attestation, workflow shape and the browser UI check.
No network, no uploads, no production renders (directors are fakes)."""
import os
import pathlib
import shutil
import subprocess

import pytest
import yaml

from pipeline import budget, director_remote as remote, previews, queue
from scripts import director_regen as regen
from test_director_remote import RIGHTS, approve, asset, entry, manifest, statuses  # noqa: F401
from test_preview_publish import DIRS, clips, directors, fake_tts, job, uploader  # noqa: F401

ROOT = pathlib.Path(__file__).resolve().parents[1]


@pytest.fixture
def bundle(tmp_path, job):
    d = tmp_path / "bundle"
    d.mkdir()
    for f in previews.job_dir("job1").iterdir():
        if f.is_file():
            shutil.copyfile(f, d / f.name)
    return d


def run(director, bundle, sha=None, gen=None, **kw):
    e = entry(director)
    return regen.regenerate("job1", director, sha or e["sha256"], gen if gen is not None else e["generation"], "Majenayu/YASGU",
                            bundle_dir=bundle, create_releases=False, **kw)


def test_regenerate_replaces_only_that_director_with_a_pending_new_version(manifest, directors, bundle, clips):
    before = {d: dict(entry(d)) for d in DIRS}
    directors["stickman"].clip = clips["green"]
    new = run("stickman", bundle)
    assert new["generation"] == 2 and new["status"] == "awaiting_review" and new["sha256"] != before["stickman"]["sha256"]
    assert new["replaced_sha256"] == before["stickman"]["sha256"]
    assert entry("realistic_footage") == before["realistic_footage"]
    assert directors["stickman"].renders == 2 and directors["realistic_footage"].renders == 1  # only that director rendered
    assert len([e for e in remote.load_manifest()["entries"] if e["director"] == "stickman"]) == 1


def test_old_approval_cannot_upload_the_new_version_and_new_approval_can(manifest, directors, bundle, clips, uploader, tmp_path):
    old = entry("stickman")["sha256"]
    directors["stickman"].clip = clips["green"]
    run("stickman", bundle)
    src = previews.video_file("job1", "stickman")
    with pytest.raises(remote.RemoteError, match="stale"):
        remote.prepare_upload("job1", "stickman", old, True, RIGHTS, src, "1-1")
    assert not uploader.calls and not queue.list_items()
    assert approve(tmp_path, "stickman", run="2")["status"] == "uploaded"
    assert uploader.calls[0]["sha"] == entry("stickman")["sha256"] != old


def test_regenerating_a_rejected_preview_makes_it_pending_again(manifest, directors, bundle, clips, uploader, tmp_path):
    remote.reject("job1", "stickman", entry("stickman")["sha256"])
    directors["stickman"].clip = clips["green"]
    run("stickman", bundle)
    assert statuses()["stickman"] == "awaiting_review"
    assert approve(tmp_path, "stickman", run="3")["status"] == "uploaded"


def test_same_video_again_is_still_a_new_pending_generation(manifest, directors, bundle):
    old = entry("stickman")["sha256"]
    new = run("stickman", bundle)  # deterministic renderer: identical bytes
    assert new["sha256"] == old and new["generation"] == 2 and new["status"] == "awaiting_review"


def test_repeated_or_stale_regenerate_requests_are_refused(manifest, directors, bundle, clips):
    old = dict(entry("stickman"))
    directors["stickman"].clip = clips["green"]
    run("stickman", bundle)
    with pytest.raises(remote.RemoteError, match="stale"):
        run("stickman", bundle, sha=old["sha256"], gen=old["generation"])  # second tap / second device
    same_sha_new_gen = run("stickman", bundle, sha=entry("stickman")["sha256"], gen=2)
    assert same_sha_new_gen["generation"] == 3
    with pytest.raises(remote.RemoteError, match="stale"):
        run("stickman", bundle, gen=2)  # right video, outdated generation


@pytest.mark.parametrize("state", ["uploading", "uploaded", "uncertain"])
def test_regenerate_never_touches_an_upload_in_flight_or_done(manifest, directors, bundle, state):
    m = remote.load_manifest()
    remote.find_entry(m, "job1", "stickman")["status"] = state
    remote.save_manifest(m)
    with pytest.raises(remote.RemoteError, match="cannot be regenerated"):
        run("stickman", bundle)
    assert directors["stickman"].renders == 1


def test_bound_queue_item_blocks_regenerate(manifest, directors, bundle, uploader, tmp_path):
    remote.prepare_upload("job1", "stickman", entry("stickman")["sha256"], True, RIGHTS, asset(tmp_path, "stickman"), "9-1")
    m = remote.load_manifest()
    remote.find_entry(m, "job1", "stickman")["status"] = "awaiting_review"  # even if the manifest lagged
    remote.save_manifest(m)
    with pytest.raises(remote.RemoteError, match="queue item"):
        run("stickman", bundle)


def test_kill_switch_and_budget_stop_a_regenerate_without_changing_anything(manifest, directors, bundle, monkeypatch):
    before = remote.load_manifest()["entries"]
    budget.set_kill(True)
    with pytest.raises(budget.KillSwitchOn):
        run("stickman", bundle)
    budget.set_kill(False)
    monkeypatch.setattr(budget, "_limit_seconds", lambda cfg=None: 0)
    with pytest.raises(budget.BudgetExceeded):
        run("stickman", bundle)
    assert remote.load_manifest()["entries"] == before and directors["stickman"].renders == 1


def test_failed_render_keeps_the_current_preview(manifest, directors, bundle):
    before = remote.load_manifest()["entries"]
    directors["stickman"].render_job = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("renderer crashed"))
    with pytest.raises(remote.RemoteError, match="fresh render failed"):
        run("stickman", bundle)
    assert remote.load_manifest()["entries"] == before


def test_regenerate_script_reports_refusals_as_annotations(manifest, monkeypatch, capsys):
    for k, v in dict(JOB_ID="job1", DIRECTOR="stickman", VIDEO_SHA256="0" * 64, GENERATION="1").items():
        monkeypatch.setenv(k, v)
    assert regen.main() == 1
    assert "::error::" in capsys.readouterr().out


# ---------------- standing rights attestation ----------------

def _script_env(monkeypatch, tmp_path, **extra):
    from scripts import director_review as script
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "out"))
    monkeypatch.setattr(script, "ROOT", tmp_path / "runner")

    def fake_download(tag, dest, repo=None):
        dest = pathlib.Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(previews.video_file("job1", "stickman"), dest)
        return dest
    monkeypatch.setattr(remote, "download_asset", fake_download)
    base = dict(JOB_ID="job1", DIRECTOR="stickman", VIDEO_SHA256=entry("stickman")["sha256"], COMMERCIAL_USE="false",
                RIGHTS_EVIDENCE="", STANDING_RIGHTS_EVIDENCE="")
    for k, v in {**base, **extra}.items():
        monkeypatch.setenv(k, v)
    return script


def test_without_the_owner_attestation_approval_is_refused_and_says_why(manifest, uploader, tmp_path, monkeypatch, capsys):
    script = _script_env(monkeypatch, tmp_path)
    assert script.main(["reserve"]) == 1
    out = capsys.readouterr().out
    assert "::error::Owner rights attestation is not set up" in out and "DIRECTOR_RIGHTS_EVIDENCE" in out
    assert not uploader.calls and not queue.list_items() and statuses()["stickman"] == "awaiting_review"


def test_standing_attestation_allows_a_one_tap_approval_and_is_stored_for_the_rights_check(manifest, uploader, tmp_path, monkeypatch):
    script = _script_env(monkeypatch, tmp_path, STANDING_RIGHTS_EVIDENCE="Owner attestation 2026-12-30")
    assert script.main(["reserve"]) == 0
    item = queue.list_items()[0]
    assert item["metadata"]["narration_rights"] == {"commercial_use": True, "evidence_reference": "Owner attestation 2026-12-30", "voice": "en-US-GuyNeural"}
    assert not uploader.calls  # reservation only; upload is the next step


def test_commercial_flag_without_evidence_is_not_enough(manifest, uploader, tmp_path, monkeypatch):
    script = _script_env(monkeypatch, tmp_path, COMMERCIAL_USE="true")
    assert script.main(["reserve"]) == 1 and not queue.list_items()


# ---------------- workflow shape ----------------

def _wf(name):
    text = (ROOT / ".github/workflows" / name).read_text(encoding="utf-8")
    return text, yaml.safe_load(text)


def test_regenerate_workflow_is_owner_only_main_only_and_cannot_upload():
    text, wf = _wf("director-regenerate.yml")
    job = wf["jobs"]["regenerate"]
    assert "github.ref == 'refs/heads/main'" in job["if"] and "github.actor == github.repository_owner" in job["if"] and "github.actor == 'Majenayush'" in job["if"]
    assert job["if"].count("github.actor") == 2
    assert wf["concurrency"] == {"group": "yasgu-state", "cancel-in-progress": False}
    assert set((wf.get("on", wf.get(True)))["workflow_dispatch"]["inputs"]) == {"director", "job_id", "video_sha256", "generation"}
    for step in job["steps"]:
        assert "${{ inputs." not in step.get("run", "")
    assert "YOUTUBE" not in text and "upload_approved" not in text and "setup_youtube_secrets" not in text  # no YouTube credentials here
    assert wf["permissions"] == {"contents": "write", "actions": "read"}


def test_review_workflow_reads_the_standing_attestation_from_a_variable():
    text, wf = _wf("director-review.yml")
    env = wf["jobs"]["decide"]["env"]
    assert env["STANDING_RIGHTS_EVIDENCE"] == "${{ vars.DIRECTOR_RIGHTS_EVIDENCE }}"


# ---------------- browser UI (mocked GitHub) ----------------

def _chrome():
    for c in (os.environ.get("CHROME_BIN"), shutil.which("google-chrome"), shutil.which("chromium"), shutil.which("chrome"),
              r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"):
        if c and pathlib.Path(c).exists():
            return c
    return shutil.which("google-chrome") or shutil.which("chromium")


def test_director_screen_in_a_real_browser(tmp_path):
    chrome, node = _chrome(), shutil.which("node")
    if not (chrome and node):
        pytest.skip("Chrome and node are needed for the browser check")
    out = pathlib.Path(os.environ.get("YASGU_UI_SHOTS") or tmp_path / "shots")
    r = subprocess.run([node, str(ROOT / "tests/ui/director_ui_check.mjs"), chrome, str(ROOT / "docs"), str(out)],
                       capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1000:]
    assert "checks passed" in r.stdout and (out / "mobile-pending.png").exists() and (out / "desktop-pending.png").exists()
