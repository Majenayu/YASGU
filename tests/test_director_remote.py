"""Pages-only approval through GitHub Actions: manifest, reservation, upload, reject, duplicates, workflow shape.

All uploads are simulated (see Uploader); no network, no GitHub calls, isolated data (conftest.py).
"""
import itertools
import json
import pathlib
import shutil
import subprocess

import pytest
import yaml

from pipeline import budget, director_remote as remote, preview_publish, previews, queue, upload
from test_preview_publish import (DIRS, LICENSED, FakeDirector, Uploader, clips, directors, fake_tts,  # noqa: F401
                                  job, uploader)

ROOT = pathlib.Path(__file__).resolve().parents[1]
RIGHTS = "Edge TTS terms, 2026-01-02"


@pytest.fixture
def manifest(tmp_path, monkeypatch, job):
    path = tmp_path / "previews.json"
    monkeypatch.setattr(remote, "MANIFEST", path)
    from scripts import director_publish
    m = remote.load_manifest()
    for e in director_publish.build_entries("job1", "Majenayu/YASGU"):
        e.pop("_file")
        remote.publish_entry(m, e)
    remote.public_manifest_check(m)
    remote.save_manifest(m)
    return path


def entry(director):
    return remote.find_entry(remote.load_manifest(), "job1", director)


def asset(tmp_path, director, content=None):
    src = previews.video_file("job1", director)
    dest = tmp_path / "dl" / director / "preview.mp4"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if content is None:
        shutil.copyfile(src, dest)
    else:
        dest.write_bytes(content)
    return dest


def approve(tmp_path, director, run="100", rights=RIGHTS, commercial=True, sha=None, content=None):
    sha = sha or entry(director)["sha256"]
    item, appr = remote.prepare_upload("job1", director, sha, commercial, rights, asset(tmp_path, director, content), f"{run}-1")
    return remote.finish_upload(item, appr)


def statuses():
    return {d: entry(d)["status"] for d in DIRS}


# ---------------- manifest ----------------

def test_manifest_holds_hashes_and_metadata_but_no_media_or_secrets(manifest):
    m = json.loads(manifest.read_text())
    assert {e["director"] for e in m["entries"]} == set(DIRS)
    text = manifest.read_text()
    for bad in ("narration_rights", "preview_binding", "evidence_reference", ".mp4\"", "token", str(manifest.parent)):
        assert bad not in text.replace("preview.mp4", "")
    for e in m["entries"]:
        assert e["sha256"] == previews.get_job("job1")["renders"][e["director"]]["sha256"] and e["status"] == "awaiting_review"
        assert e["asset_tag"] == f"preview-job1-{e['director']}-{e['sha256'][:12]}"
        assert e["meta"]["title"].endswith("#Shorts")
    with pytest.raises(remote.RemoteError):
        remote.public_manifest_check({"x": {"narration_rights": 1}})


def test_published_preview_in_flight_cannot_be_replaced(manifest):
    m = remote.load_manifest()
    m["entries"][0]["status"] = "uploading"
    with pytest.raises(remote.RemoteError):
        remote.publish_entry(m, dict(m["entries"][0], status="awaiting_review"))


# ---------------- four combinations ----------------

@pytest.mark.parametrize("chosen", [(), ("stickman",), ("realistic_footage",), DIRS])
def test_each_combination_uploads_only_the_approved_directors(manifest, uploader, tmp_path, chosen):
    shas = {d: entry(d)["sha256"] for d in DIRS}
    for n, d in enumerate(chosen):
        e = approve(tmp_path, d, run=str(200 + n))
        assert e["status"] == "uploaded" and e["youtube_url"].startswith("https://www.youtube.com/watch?v=")
    assert sorted(c["sha"] for c in uploader.calls) == sorted(shas[d] for d in chosen)
    assert statuses() == {d: ("uploaded" if d in chosen else "awaiting_review") for d in DIRS}
    assert len(queue.list_items()) == len(chosen)
    assert all(i["status"] == "uploaded_private" for i in queue.list_items())


def test_reject_is_per_director_and_blocks_later_approval(manifest, uploader, tmp_path):
    remote.reject("job1", "stickman", entry("stickman")["sha256"])
    assert statuses() == {"stickman": "rejected", "realistic_footage": "awaiting_review"}
    with pytest.raises(remote.RemoteError):
        approve(tmp_path, "stickman")
    assert approve(tmp_path, "realistic_footage")["status"] == "uploaded"
    with pytest.raises(remote.RemoteError):
        remote.reject("job1", "realistic_footage", entry("realistic_footage")["sha256"])  # already uploaded
    assert len(uploader.calls) == 1


# ---------------- stale, tampered, rights, safeguards ----------------

def test_stale_hash_or_changed_video_is_refused_before_anything_is_queued(manifest, uploader, tmp_path):
    with pytest.raises(remote.RemoteError):
        approve(tmp_path, "stickman", sha="0" * 64)
    with pytest.raises(remote.RemoteError):
        approve(tmp_path, "stickman", sha=entry("realistic_footage")["sha256"])  # hash of the other version
    with pytest.raises(remote.RemoteError, match="SHA-256"):
        approve(tmp_path, "stickman", content=b"some other video")
    with pytest.raises(remote.RemoteError):
        remote.reject("job1", "stickman", "f" * 64)
    assert not uploader.calls and not queue.list_items() and set(statuses().values()) == {"awaiting_review"}


@pytest.mark.parametrize("bad", [dict(commercial=False), dict(rights=""), dict(rights="x" * 201), dict(rights="a\nb")])
def test_rights_attestation_required(manifest, uploader, tmp_path, bad):
    with pytest.raises(remote.RemoteError):
        approve(tmp_path, "stickman", **bad)
    assert not uploader.calls and not queue.list_items()


def test_footage_credits_must_be_complete(manifest, uploader, tmp_path):
    m = remote.load_manifest()
    remote.find_entry(m, "job1", "realistic_footage")["credits"] = [{"title": "x", "page_url": "https://x.example"}]
    remote.save_manifest(m)
    with pytest.raises(remote.RemoteError, match="Footage rights"):
        approve(tmp_path, "realistic_footage")
    assert not queue.list_items() or all(i["status"] == "rejected" for i in queue.list_items())


def test_kill_switch_and_budget_block_before_reservation(manifest, uploader, tmp_path, monkeypatch):
    budget.set_kill(True)
    with pytest.raises(budget.KillSwitchOn):
        approve(tmp_path, "stickman")
    budget.set_kill(False)
    monkeypatch.setattr(budget, "_limit_seconds", lambda cfg=None: 0)
    with pytest.raises(budget.BudgetExceeded):
        approve(tmp_path, "stickman")
    assert not uploader.calls and not queue.list_items() and statuses()["stickman"] == "awaiting_review"


def test_test_mode_queue_item_never_uploads(manifest, uploader, tmp_path):
    queue.set_test_mode(True)
    try:
        with pytest.raises(PermissionError):
            approve(tmp_path, "stickman")
    finally:
        queue.set_test_mode(False)
    assert not uploader.calls


# ---------------- duplicates and outcomes ----------------

def test_second_dispatch_for_the_same_preview_never_uploads_again(manifest, uploader, tmp_path):
    approve(tmp_path, "stickman", run="1")
    with pytest.raises(remote.RemoteError, match="already uploaded"):
        approve(tmp_path, "stickman", run="2")
    assert len(uploader.calls) == 1 and len(queue.list_items()) == 1


def test_double_click_while_reserved_is_refused(manifest, uploader, tmp_path):
    item, appr = remote.prepare_upload("job1", "stickman", entry("stickman")["sha256"], True, RIGHTS, asset(tmp_path, "stickman"), "7-1")
    assert entry("stickman")["status"] == "uploading"
    with pytest.raises(remote.RemoteError, match="in progress"):
        approve(tmp_path, "stickman", run="8")
    remote.finish_upload(item, appr)
    assert len(uploader.calls) == 1


def test_failure_before_youtube_allows_a_fresh_retry_only(manifest, uploader, tmp_path):
    uploader.mode = "fail"
    with pytest.raises(RuntimeError):
        approve(tmp_path, "stickman", run="1")
    assert entry("stickman")["status"] == "awaiting_review" and queue.list_items()[0]["status"] == "rejected"
    uploader.mode = "ok"
    assert approve(tmp_path, "stickman", run="2")["status"] == "uploaded"
    assert [i["status"] for i in queue.list_items()] == ["rejected", "uploaded_private"] and len(uploader.calls) == 2


def test_uncertain_outcome_locks_the_preview(manifest, uploader, tmp_path):
    uploader.mode = "uncertain"
    with pytest.raises(upload.UploadUncertain):
        approve(tmp_path, "stickman", run="1")
    assert entry("stickman")["status"] == "uncertain" and queue.list_items()[0]["status"] == "needs_link_check"
    uploader.mode = "ok"
    with pytest.raises(remote.RemoteError, match="may already be on YouTube"):
        approve(tmp_path, "stickman", run="2")
    assert len(uploader.calls) == 1
    assert approve(tmp_path, "realistic_footage", run="3")["status"] == "uploaded"  # the other director is independent


def test_failure_after_id_saved_is_locked(manifest, uploader, tmp_path):
    uploader.mode = "after_id"
    with pytest.raises(RuntimeError):
        approve(tmp_path, "stickman", run="1")
    assert entry("stickman")["status"] == "uncertain" and queue.list_items()[0]["youtube_video_id"]


def test_bound_queue_item_cannot_be_uploaded_by_any_other_path(manifest, uploader, tmp_path):
    item, appr = remote.prepare_upload("job1", "stickman", entry("stickman")["sha256"], True, RIGHTS, asset(tmp_path, "stickman"), "5-1")
    with pytest.raises(PermissionError):
        upload.upload_approved(item, reservation="5-1")  # e.g. upload-approved.yml without the preview approval
    with pytest.raises(PermissionError):
        upload.upload_approved(item, reservation="5-1", preview_approval="other")
    assert not uploader.calls


def test_unrelated_queue_items_are_untouched(manifest, uploader, tmp_path):
    p = tmp_path / "other.mp4"
    p.write_bytes(b"other")
    other = queue.add("other topic", "facts", "s", str(p))
    queue.set_status(other["id"], "approved")
    approve(tmp_path, "stickman")
    assert queue.get(other["id"])["status"] == "approved" and len(uploader.calls) == 1


# ---------------- workflow script ----------------

def test_script_reserve_then_upload_matches_the_workflow(manifest, uploader, tmp_path, monkeypatch):
    from scripts import director_review as script
    out = tmp_path / "gh_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("GITHUB_RUN_ID", "321")
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    def fake_download(tag, dest, repo=None):
        dest = pathlib.Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(previews.video_file("job1", "stickman"), dest)
        return dest
    monkeypatch.setattr(remote, "download_asset", fake_download)
    monkeypatch.setattr(script, "ROOT", tmp_path / "runner")
    for k, v in dict(JOB_ID="job1", DIRECTOR="stickman", VIDEO_SHA256=entry("stickman")["sha256"], COMMERCIAL_USE="true", RIGHTS_EVIDENCE=RIGHTS).items():
        monkeypatch.setenv(k, v)
    assert script.main(["reserve"]) == 0
    kv = dict(l.split("=", 1) for l in out.read_text().splitlines())
    assert entry("stickman")["status"] == "uploading" and not uploader.calls  # reserved first, nothing sent yet
    monkeypatch.setenv("ITEM_ID", kv["item_id"])
    monkeypatch.setenv("APPROVAL_ID", kv["approval_id"])
    assert script.main(["upload"]) == 0 and entry("stickman")["status"] == "uploaded" and len(uploader.calls) == 1
    assert script.main(["reserve"]) == 1  # a replay is refused
    monkeypatch.setenv("DIRECTOR", "realistic_footage")
    monkeypatch.setenv("VIDEO_SHA256", entry("realistic_footage")["sha256"])
    assert script.main(["reject"]) == 0 and entry("realistic_footage")["status"] == "rejected"
    assert script.main(["bogus"]) == 1


def test_script_refuses_injection_shaped_inputs(manifest, uploader, tmp_path, monkeypatch):
    from scripts import director_review as script
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    for job_id, director in (("../../etc", "stickman"), ("job1; rm -rf /", "stickman"), ("job1", "anime")):
        for k, v in dict(JOB_ID=job_id, DIRECTOR=director, VIDEO_SHA256="a" * 64, COMMERCIAL_USE="true", RIGHTS_EVIDENCE="r").items():
            monkeypatch.setenv(k, v)
        assert script.main(["reserve"]) == 1
    assert not uploader.calls and not queue.list_items()


# ---------------- workflow and Pages UI ----------------

def _wf():
    text = (ROOT / ".github/workflows/director-review.yml").read_text(encoding="utf-8")
    return text, yaml.safe_load(text)


def test_workflow_is_owner_only_main_only_and_serialised():
    text, wf = _wf()
    on = wf.get("on", wf.get(True))
    inputs = on["workflow_dispatch"]["inputs"]
    assert set(inputs) == {"decision", "director", "job_id", "video_sha256", "commercial_use", "rights_evidence"}
    assert inputs["director"]["options"] == ["stickman", "realistic_footage"] and inputs["decision"]["options"] == ["approve_upload", "reject"]
    job = wf["jobs"]["decide"]
    assert "github.ref == 'refs/heads/main'" in job["if"] and "github.actor == github.repository_owner" in job["if"]
    assert "github.actor == 'Majenayush'" in job["if"]  # the owner's personal account is a write collaborator, not the repo owner
    assert job["if"].count("github.actor") == 2  # nobody else
    assert wf["concurrency"] == {"group": "yasgu-state", "cancel-in-progress": False}
    assert wf["permissions"] == {"contents": "write", "actions": "read"}
    # inputs reach the scripts only through env, never interpolated into shell text
    for step in job["steps"]:
        assert "${{ inputs." not in step.get("run", "") and "${{ secrets." not in step.get("run", "")
    names = [s.get("name", "") for s in job["steps"]]
    assert names.index("Commit the reservation before sending anything") < names.index("Upload to YouTube")
    assert "echo" not in text.split("YOUTUBE_TOKEN")[1][:80]


def test_pages_deploy_refreshes_after_a_decision():
    wf = yaml.safe_load((ROOT / ".github/workflows/deploy-pages.yml").read_text(encoding="utf-8"))
    names = (wf.get("on", wf.get(True)))["workflow_run"]["workflows"]
    assert "Director preview decision (approve and upload, or reject)" in names and "Director preview regenerate" in names
    assert yaml.safe_load(_wf()[0])["name"] == "Director preview decision (approve and upload, or reject)"


def test_pages_ui_is_director_only_and_calls_only_github():
    js = (ROOT / "docs/director.js").read_text(encoding="utf-8")
    assert js.count("https://api.github.com") == 1 and "localStorage.getItem(DEVICE_KEY)" in js
    assert js.count("Authorization") == 1  # the token travels only on GitHub API calls
    assert 'ref: "main"' in js and "director-review.yml" in js and "director-regenerate.yml" in js
    assert "commercial_use" not in js and "rights_evidence" not in js  # rights come from the owner's standing attestation
    assert "confirm(" not in js  # Approve is one tap; video is decrypted in the browser (test_director_player.py)
    home = (ROOT / "docs/index.html").read_text(encoding="utf-8")
    assert "director.js" in home and "app.js" not in home and "Content-Security-Policy" in home
    assert "script-src 'self'" in home and "connect-src 'self' https://api.github.com" in home
    auth = (ROOT / "docs/authorize.html").read_text(encoding="utf-8")
    assert "director.js" not in auth and "default-src 'none'" in auth
    aj = (ROOT / "docs/authorize.js").read_text(encoding="utf-8")
    assert "sessionStorage" not in aj and aj.count("localStorage.setItem") == 1
    assert "http-equiv=\"refresh\"" in (ROOT / "docs/previews.html").read_text(encoding="utf-8")
    assert (ROOT / "docs/studio.html").exists()  # old home kept, just not linked
    sw = (ROOT / "docs/sw.js").read_text(encoding="utf-8")
    assert "caches.delete" in sw and "unregister" in sw  # stale caches are cleared for returning visitors
    node = shutil.which("node")
    if node:
        for f in ("director.js", "authorize.js"):
            assert subprocess.run([node, "--check", str(ROOT / "docs" / f)]).returncode == 0
