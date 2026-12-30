"""Secure per-preview Approve & Upload. No network, no real uploads, isolated data (see conftest.py).

Every upload goes through a simulated upload_video; _youtube_service raises, so a real call cannot happen.
"""
import hashlib
import itertools
import json
import pathlib
import shutil
import subprocess
import threading

import pytest
from fastapi.testclient import TestClient

from pipeline import budget, config, preview_auth, preview_publish, previews, queue, upload
from pipeline.directors import stories

TOKEN = "t" * 12 + "-owner-test-token-" + "x" * 12
ORIGIN = "https://owner.github.io"
DIRS = ("stickman", "realistic_footage")


def fake_tts(text, voice, out_path, rate=None):
    words = text.split()
    step = 18.6 / len(words)
    pathlib.Path(out_path).write_bytes(b"fake-audio-" + text.encode())
    return [{"word": w.strip(".,?!"), "start": round(0.1 + i * step, 3), "end": round(0.1 + (i + 0.85) * step, 3)}
            for i, w in enumerate(words)]


@pytest.fixture(scope="module")
def clips(tmp_path_factory):
    d = tmp_path_factory.mktemp("clips")
    out = {}
    for name, color in (("red", "red"), ("blue", "blue"), ("green", "green")):
        p = d / f"{name}.mp4"
        subprocess.run([config.ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        f"color=c={color}:s=1080x1920:r=5:d=20", "-f", "lavfi", "-i", "sine=f=220:d=20",
                        "-c:v", "libx264", "-c:a", "aac", "-shortest", str(p)], check=True)
        out[name] = p
    return out


class FakeDirector:
    def __init__(self, clip, sources):
        self.clip, self.sources, self.renders = clip, sources, 0

    def render_job(self, sb, job_dir, out_path, **kw):
        self.renders += 1
        pathlib.Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.clip, out_path)
        return {"sources": self.sources, "notes": "fake"}


LICENSED = [{"scene": "s1", "source": "wikimedia_commons", "title": "Brain scan", "creator": "Ann", "license": "CC0",
             "license_url": "", "page_url": "https://commons.wikimedia.org/wiki/File:Brain.webm"}]


@pytest.fixture
def directors(monkeypatch, clips):
    fakes = {"stickman": FakeDirector(clips["red"], [{"scene": "s1"}]),
             "realistic_footage": FakeDirector(clips["blue"], LICENSED)}
    monkeypatch.setattr(previews, "get_director", lambda n: fakes[n])
    return fakes


@pytest.fixture
def job(directors):
    return previews.create_job(tts=fake_tts, job_id="job1")


class Uploader:
    """Simulated YouTube upload. Records what would have been sent."""

    def __init__(self):
        self.calls, self.mode, self.gate, self.entered = [], "ok", None, threading.Event()
        self._lock = threading.Lock()

    def __call__(self, video_path, title, description, tags=None, privacy="public", made_for_kids=False,
                 category_id="22", client_secret=None, thumbnail_path=None, max_retries=8, on_video_id=None):
        with self._lock:
            n = len(self.calls) + 1
            self.calls.append({"sha": hashlib.sha256(pathlib.Path(video_path).read_bytes()).hexdigest(), "title": title,
                               "privacy": privacy, "description": description, "kids": made_for_kids})
        self.entered.set()
        if self.gate:
            assert self.gate.wait(10)
        if self.mode == "uncertain":
            raise upload.UploadUncertain("reply lost")
        if self.mode == "fail":
            raise RuntimeError("Upload failed: simulated network error before any byte was accepted")
        vid = f"SIMVIDEO{n:03d}"[:11].ljust(11, "0")
        if on_video_id:
            on_video_id(vid)
        if self.mode == "after_id":
            raise RuntimeError("thumbnail step failed after the id was saved")
        return vid


@pytest.fixture
def uploader(monkeypatch):
    u = Uploader()
    monkeypatch.setattr(upload, "upload_video", u)
    monkeypatch.setattr(upload, "_youtube_service", lambda *a, **k: (_ for _ in ()).throw(AssertionError("real YouTube call")))
    return u


@pytest.fixture(autouse=True)
def owner_env(monkeypatch):
    monkeypatch.setenv("YASGU_OWNER_TOKEN", TOKEN)
    monkeypatch.setenv("YASGU_ALLOWED_ORIGINS", ORIGIN)
    monkeypatch.setattr(preview_auth, "_clock", __import__("time").time)
    preview_auth.reset()
    previews._REGENERATING.clear()
    preview_publish._IN_FLIGHT.clear()
    yield
    preview_auth.reset()


@pytest.fixture
def client():
    import dashboard.app as app_mod
    return TestClient(app_mod.app)


class Owner:
    def __init__(self, client, origin=None):
        self.c = client
        self.origin = origin
        r = client.post("/api/auth/login", json={"token": TOKEN}, headers=self._h(None, False))
        assert r.status_code == 200, r.text
        self.session, self.csrf = r.json()["session"], r.json()["csrf"]

    def _h(self, extra=None, auth=True):
        h = {}
        if self.origin:
            h["Origin"] = self.origin
        if auth:
            h["Authorization"] = "Bearer " + self.session
            h["X-CSRF-Token"] = self.csrf
        return {**h, **(extra or {})}

    def get(self, path, **kw):
        return self.c.get(path, headers=self._h(), **kw)

    def post(self, path, body=None, **kw):
        return self.c.post(path, json=body or {}, headers=self._h(), **kw)

    def sha(self, job_id, d):
        return previews.get_job(job_id)["renders"][d]["sha256"]

    def intent(self, job_id, d, sha=None):
        return self.post(f"/api/previews/{job_id}/{d}/intent", {"sha256": sha or self.sha(job_id, d)})

    def approve_upload(self, job_id, d, sha=None, intent=None, rights=True):
        sha = sha or self.sha(job_id, d)
        if intent is None:
            i = self.intent(job_id, d, sha)
            assert i.status_code == 200, i.text
            intent = i.json()["intent"]
        body = {"sha256": sha, "intent": intent}
        if rights:
            body["rights"] = {"commercial_use": True, "evidence_reference": "Edge TTS terms, 2026-01-02"}
        return self.post(f"/api/previews/{job_id}/{d}/approve-upload", body)


@pytest.fixture
def owner(client):
    return Owner(client)


def item_count():
    return len(queue.list_items())


# ---------------- four combinations ----------------

@pytest.mark.parametrize("chosen", [(), ("stickman",), ("realistic_footage",), DIRS])
def test_each_combination_uploads_only_the_approved_previews(job, uploader, owner, chosen):
    before = {d: owner.sha("job1", d) for d in DIRS}
    for d in chosen:
        r = owner.approve_upload("job1", d)
        assert r.status_code == 200 and r.json()["upload"]["state"] == "uploaded", r.text
    sent = sorted(c["sha"] for c in uploader.calls)
    assert sent == sorted(before[d] for d in chosen)
    view = {d: owner.get("/api/previews/job1").json()["job"]["renders"][d] for d in DIRS}
    for d in DIRS:
        if d in chosen:
            assert view[d]["status"] == "uploaded" and view[d]["upload"]["youtube_url"].startswith("https://www.youtube.com/watch?v=")
        else:
            assert view[d]["status"] == "preview_ready" and view[d]["upload"] is None and view[d]["can_upload"]
    assert item_count() == len(chosen)
    assert {i["status"] for i in queue.list_items()} <= {"uploaded_private"}
    for i in queue.list_items():
        assert i["metadata"]["preview_binding"]["video_sha256"] in sent


def test_uploaded_metadata_and_privacy_come_from_the_existing_config(job, uploader, owner):
    owner.approve_upload("job1", "realistic_footage")
    call = uploader.calls[0]
    assert call["title"].endswith("#Shorts") and call["privacy"] == upload._privacy_from_config()
    assert "Footage credits" in call["description"] and "commons.wikimedia.org" in call["description"]
    assert call["kids"] is False


# ---------------- authentication ----------------

def test_every_preview_route_needs_the_owner_session(job, uploader, client):
    for method, path in [("get", "/api/previews"), ("get", "/api/previews/job1"),
                         ("get", "/api/previews/job1/stickman/media-ticket"),
                         ("post", "/api/previews/job1/stickman/intent"), ("post", "/api/previews/job1/stickman/approve-upload"),
                         ("post", "/api/previews/job1/stickman/reject"), ("post", "/api/previews/job1/stickman/regenerate"),
                         ("post", "/api/auth/logout")]:
        r = getattr(client, method)(path)
        assert r.status_code == 401, (path, r.status_code)
    assert client.get("/api/previews/job1/stickman/media").status_code == 401
    assert client.get("/previews/job1/stickman.mp4").status_code in (404, 405)  # old unauthenticated route is gone
    assert not uploader.calls and item_count() == 0


def test_login_failures_wrong_token_lockout_and_unconfigured(job, client, monkeypatch):
    assert client.post("/api/auth/login", json={"token": "wrong"}).status_code == 401
    assert client.post("/api/auth/login", json={}).status_code == 401
    for _ in range(5):
        client.post("/api/auth/login", json={"token": "wrong"})
    assert client.post("/api/auth/login", json={"token": TOKEN}).status_code == 429  # locked, even for the right token
    preview_auth.reset()
    monkeypatch.setenv("YASGU_OWNER_TOKEN", "short")
    assert client.post("/api/auth/login", json={"token": "short"}).status_code == 503
    assert client.get("/api/auth/status").json() == {"ok": True, "configured": False}


def test_expired_session_is_refused(job, client, monkeypatch):
    o = Owner(client)
    assert o.get("/api/previews").status_code == 200
    now = __import__("time").time()
    monkeypatch.setattr(preview_auth, "_clock", lambda: now + preview_auth.SESSION_TTL + 1)
    assert o.get("/api/previews").status_code == 401


def test_csrf_and_origin_checks_on_mutations(job, uploader, client):
    o = Owner(client)
    sha = o.sha("job1", "stickman")
    bad_csrf = client.post("/api/previews/job1/stickman/intent", json={"sha256": sha},
                           headers={"Authorization": "Bearer " + o.session})
    assert bad_csrf.status_code == 403
    wrong = client.post("/api/previews/job1/stickman/intent", json={"sha256": sha},
                        headers={"Authorization": "Bearer " + o.session, "X-CSRF-Token": "nope"})
    assert wrong.status_code == 403
    evil = client.post("/api/previews/job1/stickman/intent", json={"sha256": sha},
                       headers={**o._h(), "Origin": "https://evil.example"})
    assert evil.status_code == 403
    assert client.post("/api/auth/login", json={"token": TOKEN}, headers={"Origin": "https://evil.example"}).status_code == 403
    ok = client.post("/api/previews/job1/stickman/intent", json={"sha256": sha}, headers={**o._h(), "Origin": ORIGIN})
    assert ok.status_code == 200
    assert not uploader.calls


def test_cors_only_for_the_configured_origin(job, client):
    pre = client.options("/api/previews", headers={"Origin": ORIGIN, "Access-Control-Request-Method": "GET"})
    assert pre.status_code == 204 and pre.headers["access-control-allow-origin"] == ORIGIN
    assert client.options("/api/previews", headers={"Origin": "https://evil.example"}).status_code == 403
    r = client.get("/api/auth/status", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers


def test_media_needs_a_ticket_bound_to_one_preview_and_hash(job, owner, client, directors):
    assert client.get("/api/previews/job1/stickman/media").status_code == 401
    t = owner.get("/api/previews/job1/stickman/media-ticket").json()["ticket"]
    ok = client.get(f"/api/previews/job1/stickman/media?ticket={t}")
    assert ok.status_code == 200 and ok.headers["content-type"] == "video/mp4" and "no-store" in ok.headers["cache-control"]
    assert client.get(f"/api/previews/job1/realistic_footage/media?ticket={t}").status_code == 401
    assert client.get("/api/previews/job1/stickman/media?ticket=garbage").status_code == 401
    ranged = client.get(f"/api/previews/job1/stickman/media?ticket={t}", headers={"Range": "bytes=0-99"})
    assert ranged.status_code == 206 and len(ranged.content) == 100
    directors["stickman"].clip = directors["stickman"].clip.with_name("green.mp4")
    owner.post("/api/previews/job1/stickman/regenerate")
    assert client.get(f"/api/previews/job1/stickman/media?ticket={t}").status_code == 401  # video changed: ticket is stale


def test_logout_ends_session_and_tickets(job, client):
    o = Owner(client)
    t = o.get("/api/previews/job1/stickman/media-ticket").json()["ticket"]
    assert o.post("/api/auth/logout").status_code == 200
    assert o.get("/api/previews").status_code == 401
    assert client.get(f"/api/previews/job1/stickman/media?ticket={t}").status_code == 401


# ---------------- explicit, fresh approval ----------------

def test_upload_requires_a_fresh_one_time_intent(job, uploader, owner):
    sha = owner.sha("job1", "stickman")
    r = owner.approve_upload("job1", "stickman", intent="forged-intent", rights=True)
    assert r.status_code == 409
    i = owner.intent("job1", "stickman").json()["intent"]
    first = owner.approve_upload("job1", "stickman", intent=i)
    again = owner.approve_upload("job1", "stickman", intent=i)  # replay / double click
    assert first.status_code == 200 and again.status_code == 409
    assert len(uploader.calls) == 1 and item_count() == 1


def test_intent_is_bound_to_preview_hash_and_session(job, uploader, owner, client):
    i = owner.intent("job1", "stickman").json()["intent"]
    other_dir = owner.approve_upload("job1", "realistic_footage", intent=i)
    assert other_dir.status_code == 409
    i = owner.intent("job1", "stickman").json()["intent"]
    wrong_sha = owner.approve_upload("job1", "stickman", sha=owner.sha("job1", "realistic_footage"), intent=i)
    assert wrong_sha.status_code == 409
    i = owner.intent("job1", "stickman").json()["intent"]
    stranger = Owner(client)
    assert stranger.approve_upload("job1", "stickman", intent=i).status_code == 409  # another session cannot spend it
    assert not uploader.calls and item_count() == 0


def test_intent_expires(job, uploader, owner, monkeypatch):
    i = owner.intent("job1", "stickman").json()["intent"]
    now = __import__("time").time()
    monkeypatch.setattr(preview_auth, "_clock", lambda: now + preview_auth.INTENT_TTL + 1)
    # the session itself is still valid, only the intent is stale
    r = owner.approve_upload("job1", "stickman", intent=i)
    assert r.status_code == 409 and not uploader.calls


def test_review_only_approval_never_uploads(job, uploader, owner):
    previews.approve("job1", "stickman", owner.sha("job1", "stickman"))  # legacy review mark / MCP approve_preview
    assert previews.get_job("job1")["renders"]["stickman"]["status"] == "approved"
    assert not uploader.calls and item_count() == 0
    preview_publish.reconcile()
    assert not uploader.calls
    assert owner.approve_upload("job1", "stickman", intent="x").status_code == 409
    assert owner.approve_upload("job1", "stickman").status_code == 200  # only a fresh click does
    assert len(uploader.calls) == 1


def test_stale_hash_and_changed_files_are_refused(job, uploader, owner):
    assert owner.intent("job1", "stickman", sha="0" * 64).status_code == 409
    video = previews.video_file("job1", "stickman")
    video.write_bytes(video.read_bytes() + b"tamper")
    assert owner.intent("job1", "stickman").status_code == 409
    d = previews.job_dir("job1")
    sbp = d / "storyboard.json"
    board = json.loads(sbp.read_text())
    board["captions"][0]["text"] = "edited"
    sbp.write_text(json.dumps(board))
    assert owner.intent("job1", "realistic_footage").status_code == 409
    assert not uploader.calls and item_count() == 0


def test_file_changed_after_intent_is_caught_before_upload(job, uploader, owner):
    i = owner.intent("job1", "stickman").json()["intent"]
    video = previews.video_file("job1", "stickman")
    video.write_bytes(video.read_bytes() + b"tamper")
    r = owner.approve_upload("job1", "stickman", intent=i)
    assert r.status_code == 409 and not uploader.calls
    assert item_count() == 0
    r = previews.get_job("job1")["renders"]["stickman"]
    assert r["upload"] is None and r["status"] == "preview_ready"  # refused before anything was reserved


def test_symlinked_or_escaping_video_is_refused(job, uploader, owner, tmp_path):
    video = previews.video_file("job1", "stickman")
    outside = tmp_path / "outside.mp4"
    shutil.copyfile(video, outside)
    video.unlink()
    try:
        video.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not permitted here")
    assert owner.intent("job1", "stickman").status_code == 409
    assert not uploader.calls


def test_video_path_escaping_the_job_folder_is_refused(job, uploader, owner, tmp_path):
    video = previews.video_file("job1", "stickman")
    outside = video.parents[2] / "outside.mp4"
    shutil.copyfile(video, outside)
    jp = previews.job_dir("job1") / "job.json"
    data = json.loads(jp.read_text())
    data["renders"]["stickman"]["video_path"] = "../outside.mp4"
    jp.write_text(json.dumps(data))
    assert owner.intent("job1", "stickman").status_code == 409
    assert not uploader.calls


@pytest.mark.parametrize("action", ["reject", "failed", "regenerate_old_hash"])
def test_rejected_failed_and_regenerated_previews_cannot_upload(directors, uploader, owner, action):
    if action == "failed":
        directors["realistic_footage"].render_job = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no footage"))
    previews.create_job(tts=fake_tts, job_id="job9")
    if action == "reject":
        assert owner.post("/api/previews/job9/stickman/reject").status_code == 200
        assert owner.intent("job9", "stickman").status_code == 409
    elif action == "failed":
        assert owner.intent("job9", "realistic_footage", sha="a" * 64).status_code in (404, 409)
    else:
        old = owner.sha("job9", "stickman")
        i = owner.intent("job9", "stickman").json()["intent"]
        directors["stickman"].clip = directors["stickman"].clip.with_name("green.mp4")
        assert owner.post("/api/previews/job9/stickman/regenerate").status_code == 200
        assert owner.sha("job9", "stickman") != old
        assert owner.approve_upload("job9", "stickman", sha=old, intent=i).status_code == 409  # intent for the old video
        assert owner.intent("job9", "stickman", sha=old).status_code == 409
    assert not uploader.calls and item_count() == 0


def test_regenerate_clears_approval_and_affects_only_that_director(job, uploader, owner, directors):
    previews.approve("job1", "stickman", owner.sha("job1", "stickman"))
    other = owner.sha("job1", "realistic_footage")
    directors["stickman"].clip = directors["stickman"].clip.with_name("green.mp4")
    r = owner.post("/api/previews/job1/stickman/regenerate")
    assert r.status_code == 200
    s = previews.get_job("job1")["renders"]["stickman"]
    assert s["status"] == "preview_ready" and s["approval"] is None and s["generation"] == 2
    assert owner.sha("job1", "realistic_footage") == other
    assert directors["realistic_footage"].renders == 1


def test_reject_and_regenerate_refused_after_upload(job, uploader, owner):
    assert owner.approve_upload("job1", "stickman").status_code == 200
    assert owner.post("/api/previews/job1/stickman/reject").status_code == 409
    assert owner.post("/api/previews/job1/stickman/regenerate").status_code == 409
    assert owner.intent("job1", "stickman").status_code == 409
    assert len(uploader.calls) == 1


# ---------------- rights, kill switch, budget ----------------

def test_rights_attestation_is_required(job, uploader, owner):
    r = owner.approve_upload("job1", "stickman", rights=False)
    assert r.status_code == 409 and "rights" in r.json()["error"].lower()
    i = owner.intent("job1", "stickman").json()["intent"]
    r = owner.post("/api/previews/job1/stickman/approve-upload",
                   {"sha256": owner.sha("job1", "stickman"), "intent": i,
                    "rights": {"commercial_use": True, "evidence_reference": "  "}})
    assert r.status_code == 409
    i = owner.intent("job1", "stickman").json()["intent"]
    r = owner.post("/api/previews/job1/stickman/approve-upload",
                   {"sha256": owner.sha("job1", "stickman"), "intent": i,
                    "rights": {"commercial_use": "yes", "evidence_reference": "ref"}})
    assert r.status_code == 409
    assert not uploader.calls and item_count() == 0
    assert previews.get_job("job1")["renders"]["stickman"]["status"] == "preview_ready"


def test_footage_without_license_is_refused(directors, uploader, owner):
    directors["realistic_footage"].sources = [{"scene": "s1", "title": "Clip", "page_url": "https://x.example/a"}]
    previews.create_job(tts=fake_tts, job_id="job3")
    assert owner.intent("job3", "realistic_footage").status_code == 409
    assert owner.get("/api/previews/job3").json()["job"]["renders"]["realistic_footage"]["metadata"].get("error")
    assert owner.intent("job3", "stickman").status_code == 200  # the other version is unaffected
    assert not uploader.calls


def test_kill_switch_blocks_intent_and_upload(job, uploader, owner):
    i = owner.intent("job1", "stickman").json()["intent"]
    budget.set_kill(True)
    r = owner.approve_upload("job1", "stickman", intent=i)
    assert r.status_code == 423 and not uploader.calls and item_count() == 0
    assert owner.intent("job1", "stickman").status_code == 423
    assert owner.post("/api/previews/job1/stickman/regenerate").status_code == 423
    assert owner.get("/api/previews").json()["budget"]["kill_switch"] is True
    budget.set_kill(False)
    assert owner.approve_upload("job1", "stickman").status_code == 200


def test_kill_switch_during_the_final_checks_leaves_nothing_approved(job, uploader, owner, monkeypatch):
    i = owner.intent("job1", "stickman").json()["intent"]
    real = preview_publish._reserve

    def reserve_then_kill(*a, **k):
        out = real(*a, **k)
        budget.set_kill(True)  # flipped after reservation, before the queue item is created
        return out
    monkeypatch.setattr(preview_publish, "_reserve", reserve_then_kill)
    r = owner.approve_upload("job1", "stickman", intent=i)
    assert r.status_code == 502 and not uploader.calls
    assert all(x["status"] != "approved" for x in queue.list_items())
    assert previews.get_job("job1")["renders"]["stickman"]["upload"]["state"] == "failed"


def test_budget_exhausted_blocks(job, uploader, owner, monkeypatch):
    monkeypatch.setattr(budget, "_limit_seconds", lambda cfg=None: 0)
    assert owner.intent("job1", "stickman").status_code == 423
    assert not uploader.calls


# ---------------- queue isolation ----------------

def test_unrelated_queue_entries_are_never_uploaded(job, uploader, owner, tmp_path):
    vids = []
    for n in range(4):
        p = tmp_path / f"q{n}.mp4"
        p.write_bytes(b"queue video %d" % n)
        vids.append(queue.add(f"topic {n}", "facts", "script", str(p)))
    queue.set_status(vids[0]["id"], "approved")           # a normal approved production item
    queue.set_status(vids[1]["id"], "rejected")
    queue.set_status(vids[2]["id"], "needs_regenerate")
    r = owner.approve_upload("job1", "stickman")
    assert r.status_code == 200 and len(uploader.calls) == 1
    by_id = {i["id"]: i for i in queue.list_items()}
    assert by_id[vids[0]["id"]]["status"] == "approved" and by_id[vids[0]["id"]]["youtube_video_id"] is None
    assert by_id[vids[1]["id"]]["status"] == "rejected" and by_id[vids[2]["id"]]["status"] == "needs_regenerate"
    assert by_id[vids[3]["id"]]["status"] == "pending_approval"
    assert uploader.calls[0]["sha"] == owner.sha("job1", "stickman")


def test_test_queue_items_can_never_upload(job, uploader, owner):
    queue.set_test_mode(True)
    try:
        r = owner.approve_upload("job1", "stickman")
    finally:
        queue.set_test_mode(False)
    assert r.status_code == 502 and not uploader.calls
    assert previews.get_job("job1")["renders"]["stickman"]["upload"]["state"] == "failed"
    assert all(i["status"] != "approved" for i in queue.list_items())


def test_preview_queue_items_refuse_every_other_upload_path(job, uploader, owner, client):
    owner.approve_upload("job1", "stickman")
    item = queue.list_items()[0]
    assert item["status"] == "uploaded_private"
    # a fresh bound item that never went through the preview gate
    raw = queue.add("x", "facts", "s", item["video_path"], metadata={**item["metadata"]})
    queue.set_status(raw["id"], "approved")
    with pytest.raises(PermissionError):
        upload.upload_approved(raw["id"])
    with pytest.raises(PermissionError):
        upload.upload_approved(raw["id"], preview_approval="guess")
    assert client.post(f"/api/items/{raw['id']}/upload").status_code == 400
    no_rights = queue.add("x", "facts", "s", item["video_path"],
                          metadata={**item["metadata"], "narration_rights": {}})
    queue.set_status(no_rights["id"], "approved")
    with pytest.raises(PermissionError, match="narration-rights"):
        upload.upload_approved(no_rights["id"], preview_approval=item["metadata"]["preview_binding"]["approval_id"])
    assert len(uploader.calls) == 1


def test_bound_item_refuses_a_file_that_changed(job, uploader, owner):
    owner.approve_upload("job1", "stickman")
    item = queue.list_items()[0]
    b = item["metadata"]["preview_binding"]
    p = pathlib.Path(item["video_path"])
    clone = p.with_name("clone.mp4")
    clone.write_bytes(p.read_bytes() + b"x")
    new = queue.add("t", "facts", "s", str(clone), metadata={**item["metadata"]})
    queue.set_status(new["id"], "approved")
    with pytest.raises(PermissionError):
        upload.upload_approved(new["id"], preview_approval=b["approval_id"])
    assert len(uploader.calls) == 1


# ---------------- duplicates, races, retries ----------------

def test_second_upload_of_an_uploaded_preview_is_refused(job, uploader, owner):
    assert owner.approve_upload("job1", "stickman").status_code == 200
    r = owner.approve_upload("job1", "stickman", intent="replayed-old-intent")
    assert r.status_code == 409
    with pytest.raises(preview_publish.PublishRefused):
        preview_publish.approve_and_upload("job1", "stickman", owner.sha("job1", "stickman"),
                                           {"commercial_use": True, "evidence_reference": "r"})
    assert len(uploader.calls) == 1 and item_count() == 1


def _race(client_factory, jobs_dirs, owner_count=2):
    results, owners = [], [client_factory() for _ in range(owner_count)]
    intents = [(o, j, d, o.intent(j, d).json()["intent"]) for o, (j, d) in zip(owners, itertools.cycle(jobs_dirs))]
    go = threading.Barrier(len(intents))

    def work(o, j, d, i):
        go.wait()
        results.append((j, d, o.approve_upload(j, d, intent=i).status_code))
    threads = [threading.Thread(target=work, args=x) for x in intents]
    [t.start() for t in threads]
    return threads, results


def test_two_owners_double_clicking_the_same_preview_upload_once(job, uploader, client):
    uploader.gate = threading.Event()
    threads, results = _race(lambda: Owner(TestClient(client.app)), [("job1", "stickman")], 2)
    assert uploader.entered.wait(10)
    uploader.gate.set()
    [t.join(15) for t in threads]
    assert sorted(c for _, _, c in results) == [200, 409]
    assert len(uploader.calls) == 1 and item_count() == 1


def test_same_intent_from_two_requests_is_spent_once(job, uploader, client):
    o = Owner(client)
    i = o.intent("job1", "stickman").json()["intent"]
    uploader.gate = threading.Event()
    out = []
    ts = [threading.Thread(target=lambda: out.append(_with(o, i).status_code)) for _ in range(3)]
    [t.start() for t in ts]
    assert uploader.entered.wait(10)
    uploader.gate.set()
    [t.join(15) for t in ts]
    assert sorted(out) == [200, 409, 409] and len(uploader.calls) == 1


def _with(o, intent):
    return o.approve_upload("job1", "stickman", intent=intent)


def test_two_different_previews_at_once_never_corrupt_or_duplicate(job, uploader, client):
    uploader.gate = threading.Event()
    threads, results = _race(lambda: Owner(TestClient(client.app)), [("job1", "stickman"), ("job1", "realistic_footage")], 2)
    assert uploader.entered.wait(10)
    uploader.gate.set()
    [t.join(20) for t in threads]
    codes = sorted(c for _, _, c in results)
    assert codes in ([200, 200], [200, 409])  # the second may be told to wait (busy) and retry
    done = {(j, d) for j, d, c in results if c == 200}
    assert len(uploader.calls) == len(done)
    assert len({c["sha"] for c in uploader.calls}) == len(uploader.calls)
    for d in DIRS:
        state = previews.get_job("job1")["renders"][d]["upload"]
        assert (state or {}).get("state") == ("uploaded" if ("job1", d) in done else None)


def test_busy_backend_refuses_without_changing_the_other_preview(job, uploader, owner):
    assert preview_publish._UPLOAD_GUARD.acquire(blocking=False)
    try:
        r = owner.approve_upload("job1", "stickman")
    finally:
        preview_publish._UPLOAD_GUARD.release()
    assert r.status_code == 409 and "running" in r.json()["error"]
    assert previews.get_job("job1")["renders"]["stickman"]["status"] == "preview_ready" and item_count() == 0
    assert owner.approve_upload("job1", "stickman").status_code == 200


def test_uncertain_outcome_is_locked_and_never_retried(job, uploader, owner):
    uploader.mode = "uncertain"
    r = owner.approve_upload("job1", "stickman")
    assert r.status_code == 202 and r.json()["uncertain"] is True
    item = queue.list_items()[0]
    assert item["status"] == "needs_link_check" and item["youtube_video_id"] is None
    s = previews.get_job("job1")["renders"]["stickman"]
    assert s["status"] == "upload_uncertain" and s["upload"]["state"] == "uncertain"
    uploader.mode = "ok"
    assert owner.intent("job1", "stickman").status_code == 409
    assert owner.approve_upload("job1", "stickman", intent="x").status_code == 409
    assert owner.post("/api/previews/job1/stickman/reject").status_code == 409
    assert owner.post("/api/previews/job1/stickman/regenerate").status_code == 409
    assert len(uploader.calls) == 1
    # recovery is the existing safe path: link the video already on YouTube
    linked = queue.link_existing(item["id"], "https://youtu.be/ABCDEFGHIJK")
    assert linked["status"] == "uploaded_private"
    other = owner.approve_upload("job1", "realistic_footage")  # the other version is independent
    assert other.status_code == 200 and len(uploader.calls) == 2


def test_failure_before_youtube_closes_the_item_and_allows_a_fresh_retry(job, uploader, owner):
    uploader.mode = "fail"
    r = owner.approve_upload("job1", "stickman")
    assert r.status_code == 502 and r.json()["ok"] is False
    first = queue.list_items()[0]
    assert first["status"] == "rejected"  # not left approved for any other caller
    s = previews.get_job("job1")["renders"]["stickman"]
    assert s["status"] == "preview_ready" and s["upload"]["state"] == "failed" and s["upload"]["attempts"] == 1
    assert owner.get("/api/previews").json()["jobs"][0]["renders"]["stickman"]["can_upload"]
    uploader.mode = "ok"
    again = owner.approve_upload("job1", "stickman")  # a brand-new explicit approval
    assert again.status_code == 200
    items = queue.list_items()
    assert len(items) == 2 and items[0]["status"] == "rejected" and items[1]["status"] == "uploaded_private"
    assert previews.get_job("job1")["renders"]["stickman"]["upload"]["attempts"] == 2
    assert len(uploader.calls) == 2


def test_failure_after_youtube_returned_an_id_is_never_retried(job, uploader, owner):
    uploader.mode = "after_id"
    r = owner.approve_upload("job1", "stickman")
    assert r.status_code == 202
    item = queue.list_items()[0]
    assert item["status"] == "needs_link_check" and item["youtube_video_id"]
    assert owner.intent("job1", "stickman").status_code == 409


def test_interrupted_backend_is_reconciled_without_uploading(job, uploader, owner):
    # crash after the queue item was approved but before the upload started
    sha = owner.sha("job1", "stickman")
    preview_publish._reserve("job1", "stickman", sha, {"commercial_use": True, "evidence_reference": "r"})
    assert previews.get_job("job1")["renders"]["stickman"]["upload"]["state"] == "reserved"
    assert preview_publish.reconcile() == 1
    s = previews.get_job("job1")["renders"]["stickman"]
    assert s["status"] == "preview_ready" and s["upload"]["state"] == "failed"
    # crash in the middle of an upload: outcome unknown, so locked
    approval_id, rights, path, sb = preview_publish._reserve("job1", "stickman", sha, {"commercial_use": True, "evidence_reference": "r"})
    item = queue.add("t", "facts", "s", str(path), metadata={"title": "t", "preview_binding": {"job_id": "job1", "director": "stickman"}})
    queue.set_status(item["id"], "approved")
    queue.mark_uploading(item["id"])
    preview_publish._set("job1", "stickman", state="uploading", queue_item_id=item["id"])
    assert preview_publish.reconcile() >= 1
    s = previews.get_job("job1")["renders"]["stickman"]
    assert s["upload"]["state"] == "uncertain" and queue.get(item["id"])["status"] == "needs_link_check"
    assert not uploader.calls


def test_orphan_approved_preview_item_is_closed(job, uploader, owner):
    it = queue.add("t", "facts", "s", "x.mp4", metadata={"title": "t", "preview_binding": {"job_id": "job1", "director": "stickman"}})
    queue.set_status(it["id"], "approved")
    owner.get("/api/previews")  # listing reconciles
    assert queue.get(it["id"])["status"] == "rejected"


def test_public_export_hides_binding_and_rights_reference(job, uploader, owner):
    owner.approve_upload("job1", "stickman")
    from scripts import export_dashboard_data as ex
    pub = ex.public_item(queue.list_items()[0])
    assert "preview_binding" not in pub["metadata"] and "narration_rights" not in pub["metadata"]
    assert "video_path" not in pub and "Edge TTS" not in json.dumps(pub)


def test_api_responses_leak_no_secret_or_absolute_path(job, uploader, owner):
    body = json.dumps(owner.get("/api/previews").json())
    assert TOKEN not in body and str(config.OUTPUT_DIR) not in body and owner.session not in body
    assert "sources" not in body.replace("source_count", "")


# ---------------- backends ----------------

def test_remote_backend_serves_only_the_preview_api(job, monkeypatch):
    monkeypatch.setenv("YASGU_ALLOWED_HOSTS", "previews.example.com")
    from dashboard import preview_server
    c = TestClient(preview_server.build_app(), base_url="https://previews.example.com")
    assert c.get("/api/health").json()["auth_configured"] is True
    for path in ("/api/state", "/api/queue", "/api/budget", "/", "/index.html", "/data/state.json", "/openapi.json", "/docs",
                 "/preview/abc", "/api/kill"):
        assert c.get(path).status_code in (404, 405), path
    assert c.post("/api/kill", json={"on": True}).status_code in (404, 405)
    assert c.get("/api/previews").status_code == 401
    bad = TestClient(preview_server.build_app(), base_url="https://evil.example.com")
    assert bad.get("/api/health").status_code == 400  # host header not allowed (DNS rebinding)
    o = Owner(c)
    assert o.get("/api/previews").status_code == 200


def test_full_dashboard_refuses_proxied_requests_except_previews(job, client):
    h = {"X-Forwarded-For": "203.0.113.9"}
    assert client.get("/api/state", headers=h).status_code == 403
    assert client.post("/api/kill", json={"on": True}, headers=h).status_code == 403
    assert client.get("/api/previews", headers=h).status_code == 401  # reachable, but needs the owner session
    assert client.get("/api/state").status_code == 200  # local use unchanged


def test_existing_dashboard_actions_still_work(job, client):
    assert client.get("/api/health").json()["ok"]
    assert client.get("/api/budget").status_code == 200
    k = client.post("/api/kill", json={"on": True}).json()
    assert k["budget"]["kill_switch"] is True
    client.post("/api/kill", json={"on": False})


# ---------------- frontend ----------------

DOCS = pathlib.Path(__file__).resolve().parents[1] / "docs"


def test_frontend_files_are_wired_and_hold_no_secret():
    js = (DOCS / "previews.js").read_text(encoding="utf-8")
    assert "localStorage.setItem(BASE_KEY" in js and js.count("localStorage") == 2  # only the backend address
    assert "owner token" in js.lower() and "YASGU_OWNER_TOKEN" not in js
    assert "Approve &amp; Upload" in js and "regenerate" in js and "reject" in js and "data-pv=\"upload\"" in js
    assert "previews.js" in (DOCS / "studio.html").read_text(encoding="utf-8", errors="replace")  # hidden local studio
    assert 'previews: window.vPreviews' in (DOCS / "app.js").read_text(encoding="utf-8")
    page = (DOCS / "previews.html").read_text(encoding="utf-8")
    assert 'url=./' in page and "<script" not in page  # old entrypoint now leads to the director screen


def test_frontend_syntax():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    for f in ("previews.js", "app.js"):
        r = subprocess.run([node, "--check", str(DOCS / f)], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
