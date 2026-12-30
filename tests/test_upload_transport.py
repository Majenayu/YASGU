"""Run 52714315655: the first resumable chunk raised RedirectMissingLocation. Reproduce it against a local fake of the
YouTube resumable protocol, prove the fix, and pin down how chunk failures are classified. No network, no real upload."""
import http.server
import json
import pathlib
import shutil
import threading

import httplib2
import pytest

from pipeline import director_remote as remote, queue, upload
from test_director_remote import RIGHTS, asset, entry, manifest  # noqa: F401
from test_preview_publish import DIRS, clips, directors, fake_tts, job  # noqa: F401


class FakeResumable(http.server.BaseHTTPRequestHandler):
    """POST starts a session (200 + Location). PUT chunks get 308 with Range and NO Location until the last byte."""
    received = 0
    total = None
    log = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        FakeResumable.total = int(self.headers.get("X-Upload-Content-Length", "0"))
        self.rfile.read(int(self.headers.get("Content-Length", "0") or 0))
        FakeResumable.log.append(("POST", 200))  # logged before replying so the client never races the log
        self.send_response(200)
        self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/upload/session1")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_PUT(self):
        n = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(n)
        FakeResumable.received += n
        if FakeResumable.received < FakeResumable.total:
            FakeResumable.log.append(("PUT", 308))
            self.send_response(308)  # "Resume Incomplete": no Location header, exactly like YouTube
            self.send_header("Range", f"bytes=0-{FakeResumable.received - 1}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = json.dumps({"id": "LOCALVID123"}).encode()
        FakeResumable.log.append(("PUT", 200))  # record before replying so the client never races the log
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def server():
    FakeResumable.received, FakeResumable.total, FakeResumable.log = 0, None, []
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeResumable)
    t = threading.Thread(target=s.serve_forever, daemon=True)
    t.start()
    yield s
    s.shutdown()


def _request(http_obj, port, video):
    from googleapiclient.http import HttpRequest, MediaFileUpload
    media = MediaFileUpload(str(video), mimetype="video/mp4", chunksize=upload.CHUNK_SIZE, resumable=True)
    return HttpRequest(http_obj, lambda resp, content: json.loads(content), f"http://127.0.0.1:{port}/upload/youtube/v3/videos?uploadType=resumable",
                       method="POST", body="{}", headers={"content-type": "application/json"}, methodId="youtube.videos.insert",
                       resumable=media)


@pytest.fixture
def video(tmp_path):
    p = tmp_path / "v.mp4"
    p.write_bytes(b"\x00" * (upload.CHUNK_SIZE * 3 + 12345))  # 4 chunks, like the 4.1 MB stickman preview
    return p


def test_plain_httplib2_reproduces_the_incident(server, video):
    req = _request(httplib2.Http(timeout=30), server.server_port, video)
    with pytest.raises(httplib2.RedirectMissingLocation):
        while True:
            _, resp = req.next_chunk()
            if resp:
                break
    assert FakeResumable.log == [("POST", 200)] or FakeResumable.log[-1] == ("PUT", 308)  # died on the first 308


def test_fixed_client_completes_the_resumable_upload(server, video):
    http_obj = upload._build_http()
    assert 308 not in http_obj.redirect_codes and http_obj.timeout == upload.HTTP_TIMEOUT
    req = _request(http_obj, server.server_port, video)
    resp, chunks = None, 0
    while resp is None:
        status, resp = req.next_chunk()
        chunks += 1
    assert resp == {"id": "LOCALVID123"} and chunks == 4
    assert [c for _, c in FakeResumable.log] == [200, 308, 308, 308, 200]
    assert FakeResumable.received == video.stat().st_size


def test_service_uses_the_fixed_client(monkeypatch):
    built = {}
    import googleapiclient.discovery as disc
    monkeypatch.setattr(upload, "_get_creds", lambda secret=None: object())
    monkeypatch.setattr(disc, "build", lambda *a, **k: built.update(k) or "svc")
    import google_auth_httplib2
    monkeypatch.setattr(google_auth_httplib2, "AuthorizedHttp", lambda creds, http=None: http)
    assert upload._youtube_service() == "svc"
    assert 308 not in built["http"].redirect_codes


# ---------------- classification of chunk failures ----------------

class FakeReq:
    """Imitates googleapiclient's resumable HttpRequest: session URI, progress, chunk by chunk."""

    def __init__(self, size, fail_at_chunk=None, exc=None, session=True):
        self.size, self.fail_at, self.exc, self.n = size, fail_at_chunk, exc, 0
        self.resumable_uri = None
        self.resumable_progress = 0
        self.session = session

    def next_chunk(self):
        self.n += 1
        if self.session:
            self.resumable_uri = "https://upload.example/session"
        if self.n == self.fail_at:
            raise self.exc
        self.resumable_progress = min(self.size, self.resumable_progress + upload.CHUNK_SIZE)
        if self.resumable_progress >= self.size:
            return None, {"id": "FAKEVID0001"}

        class S:
            resumable_progress = self.resumable_progress

            def progress(s):
                return self.resumable_progress / self.size
        return S(), None


class FakeYT:
    def __init__(self, req, uploads=()):
        self.req, self.uploads = req, uploads

    def videos(self):
        req = self.req

        class V:
            def insert(self, **kw):
                return req
        return V()

    def channels(self):
        class C:
            def list(self, **kw):
                class R:
                    def execute(self):
                        return {"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UU1"}}}]}
                return R()
        return C()

    def playlistItems(self):
        uploads = self.uploads

        class P:
            def list(self, **kw):
                class R:
                    def execute(self):
                        return {"items": list(uploads)}
                return R()
        return P()


REDIRECT = httplib2.RedirectMissingLocation("Redirected but the response is missing a Location: header.", None, b"")


def _item(tmp_path, size):
    v = tmp_path / "video.mp4"
    v.write_bytes(b"\x01" * size)
    item = queue.add("Topic", "facts", "s", str(v))
    queue.set_status(item["id"], "approved")
    return item, v


@pytest.mark.parametrize("fail_at", [1, 2, 3])
def test_failure_before_the_last_chunk_is_locked_because_youtube_keeps_a_record(tmp_path, monkeypatch, fail_at):
    """Run 52714315655 left public record mPdZbhgk7GA (uploaded, never processed) after only chunk 1 of 4."""
    size = upload.CHUNK_SIZE * 3 + 10  # 4 chunks
    item, _ = _item(tmp_path, size)
    req = FakeReq(size, fail_at_chunk=fail_at, exc=REDIRECT)
    monkeypatch.setattr(upload, "_youtube_service", lambda client_secret=None: FakeYT(req))
    with pytest.raises(upload.UploadIncomplete) as err:
        upload.upload_approved(item["id"])
    assert isinstance(err.value, upload.UploadUncertain) and "Do not approve again" in str(err.value)
    after = queue.get(item["id"])
    assert after["status"] == "needs_link_check" and after["youtube_video_id"] is None
    assert "Nothing reached YouTube" not in (after["upload_note"] or "")
    monkeypatch.setattr(upload, "_youtube_service", lambda client_secret=None: (_ for _ in ()).throw(AssertionError("must not upload again")))
    with pytest.raises(RuntimeError, match="needs link check"):
        upload.upload_approved(item["id"])


def test_incomplete_upload_names_the_partial_record_found_on_the_channel(tmp_path, monkeypatch):
    import datetime
    size = upload.CHUNK_SIZE * 3 + 10
    item, _ = _item(tmp_path, size)
    title = upload.metadata_mod.for_item(queue.get(item["id"]))["title"]
    now = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    partial = [{"snippet": {"title": title, "publishedAt": now, "resourceId": {"videoId": "mPdZbhgk7GA"}}}]
    req = FakeReq(size, fail_at_chunk=1, exc=REDIRECT)
    monkeypatch.setattr(upload, "_youtube_service", lambda client_secret=None: FakeYT(req, partial))
    with pytest.raises(upload.UploadIncomplete) as err:
        upload.upload_approved(item["id"])
    assert err.value.partial_video_id == "mPdZbhgk7GA" and "mPdZbhgk7GA" in err.value.note
    after = queue.get(item["id"])
    assert after["status"] == "needs_link_check" and after["youtube_video_id"] is None  # a broken record is not "uploaded"
    assert "mPdZbhgk7GA" in after["upload_note"]


def test_failure_on_the_last_chunk_is_uncertain_and_locked(tmp_path, monkeypatch):
    size = upload.CHUNK_SIZE * 3 + 10
    item, _ = _item(tmp_path, size)
    req = FakeReq(size, fail_at_chunk=4, exc=REDIRECT)
    monkeypatch.setattr(upload, "_youtube_service", lambda client_secret=None: FakeYT(req))
    with pytest.raises(upload.UploadUncertain):
        upload.upload_approved(item["id"])
    after = queue.get(item["id"])
    assert after["status"] == "needs_link_check"
    monkeypatch.setattr(upload, "_youtube_service", lambda client_secret=None: (_ for _ in ()).throw(AssertionError("must not upload again")))
    with pytest.raises(RuntimeError, match="needs link check"):
        upload.upload_approved(item["id"])


def test_single_chunk_failure_is_uncertain(tmp_path, monkeypatch):
    size = 1000  # whole file in the first (and last) chunk
    item, _ = _item(tmp_path, size)
    req = FakeReq(size, fail_at_chunk=1, exc=REDIRECT)
    monkeypatch.setattr(upload, "_youtube_service", lambda client_secret=None: FakeYT(req))
    with pytest.raises(upload.UploadUncertain):
        upload.upload_approved(item["id"])
    assert queue.get(item["id"])["status"] == "needs_link_check"


def test_failure_before_a_session_exists_reached_nothing(tmp_path, monkeypatch):
    size = upload.CHUNK_SIZE * 2
    item, _ = _item(tmp_path, size)
    req = FakeReq(size, fail_at_chunk=1, exc=RuntimeError("quotaExceeded"), session=False)
    monkeypatch.setattr(upload, "_youtube_service", lambda client_secret=None: FakeYT(req))
    with pytest.raises(RuntimeError, match="Upload failed"):
        upload.upload_approved(item["id"])
    assert queue.get(item["id"])["upload_note"] == "Upload failed. Nothing reached YouTube. You can retry."


def test_last_chunk_failure_recovered_by_lookup(tmp_path, monkeypatch):
    import datetime
    size = upload.CHUNK_SIZE + 5
    item, _ = _item(tmp_path, size)
    title = upload.metadata_mod.for_item(queue.get(item["id"]))["title"]
    now = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    found = [{"snippet": {"title": title, "publishedAt": now, "resourceId": {"videoId": "FOUNDVID001"}}}]
    req = FakeReq(size, fail_at_chunk=2, exc=REDIRECT)
    monkeypatch.setattr(upload, "_youtube_service", lambda client_secret=None: FakeYT(req, found))
    res = upload.upload_approved(item["id"])
    assert res["youtube_video_id"] == "FOUNDVID001" and queue.get(item["id"])["status"] == "uploaded_private"


def test_retryable_errors_on_middle_chunks_still_retry(tmp_path, monkeypatch):
    size = upload.CHUNK_SIZE * 3 + 10
    item, _ = _item(tmp_path, size)
    req = FakeReq(size, fail_at_chunk=2, exc=TimeoutError("timed out"))
    monkeypatch.setattr(upload, "_sleep", lambda s: None)
    monkeypatch.setattr(upload, "_youtube_service", lambda client_secret=None: FakeYT(req))
    res = upload.upload_approved(item["id"])  # one timeout, then the remaining chunks succeed
    assert res["youtube_video_id"] == "FAKEVID0001"


# ---------------- the director workflow on this exact incident ----------------

def _run_upload(monkeypatch, tmp_path, exc_chunk, size_chunks=4):
    from scripts import director_review as script
    total_size = pathlib.Path(asset(tmp_path, "stickman")).stat().st_size
    monkeypatch.setattr(upload, "CHUNK_SIZE", max(1024, total_size // size_chunks + 1))  # same chunk count as the 4.1 MB original
    sha = entry("stickman")["sha256"]
    item, appr = remote.prepare_upload("job1", "stickman", sha, True, RIGHTS, asset(tmp_path, "stickman"), "52714315655-1")
    total = pathlib.Path(queue.get(item)["video_path"]).stat().st_size
    req = FakeReq(total, fail_at_chunk=exc_chunk, exc=REDIRECT)
    monkeypatch.setattr(upload, "_youtube_service", lambda client_secret=None: FakeYT(req))
    for k, v in dict(ITEM_ID=item, APPROVAL_ID=appr, JOB_ID="job1", DIRECTOR="stickman", VIDEO_SHA256=sha, GITHUB_RUN_ID="52714315655").items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    return script.main(["upload"]), item


def test_incident_first_chunk_failure_locks_the_card_so_a_second_approval_cannot_duplicate(manifest, tmp_path, monkeypatch, capsys):
    """Replays 52714315655 followed by the second approval 52727549541 that created duplicate 9wb5h3QnbN0."""
    code, item = _run_upload(monkeypatch, tmp_path, exc_chunk=1)
    out = capsys.readouterr().out
    assert code == 2 and "NEEDS LINK CHECK" in out
    e = entry("stickman")
    assert e["status"] == "uncertain" and e["notice"]["run_id"] == "52714315655"
    assert "Do not approve again" in e["notice"]["message"] and "Nothing was uploaded" not in e["notice"]["message"]
    assert queue.get(item)["status"] == "needs_link_check"
    # the second approval is refused before any download, reservation or upload
    monkeypatch.setattr(upload, "_youtube_service", lambda client_secret=None: (_ for _ in ()).throw(AssertionError("no upload")))
    with pytest.raises(remote.RemoteError, match="may already be on YouTube"):
        remote.prepare_upload("job1", "stickman", e["sha256"], True, RIGHTS, asset(tmp_path, "stickman"), "52727549541-1")
    assert len(queue.list_items()) == 1


def test_incident_on_the_last_chunk_locks_the_card(manifest, tmp_path, monkeypatch, capsys):
    code, item = _run_upload(monkeypatch, tmp_path, exc_chunk=4)
    assert code == 2 and "NEEDS LINK CHECK" in capsys.readouterr().out
    e = entry("stickman")
    assert e["status"] == "uncertain" and "Check YouTube" in e["notice"]["message"]
    assert queue.get(item)["status"] == "needs_link_check"
    with pytest.raises(remote.RemoteError, match="may already be on YouTube"):
        remote.prepare_upload("job1", "stickman", e["sha256"], True, RIGHTS, asset(tmp_path, "stickman"), "2-1")


# ---------------- stale checkout (run 52727568387) ----------------

def test_every_state_writing_workflow_checks_out_the_branch_tip():
    """Queued runs in the yasgu-state group used to check out the commit they were queued on, missing the previous
    run's reservation and outcome (regenerate 52727568387 hit a merge conflict; a stale approval could duplicate)."""
    import yaml
    root = pathlib.Path(__file__).resolve().parents[1] / ".github" / "workflows"
    checked = []
    for f in sorted(root.glob("*.yml")):
        wf = yaml.safe_load(f.read_text(encoding="utf-8"))
        if (wf.get("concurrency") or {}).get("group") != "yasgu-state":
            continue
        for job in wf["jobs"].values():
            for step in job["steps"]:
                if str(step.get("uses", "")).startswith("actions/checkout"):
                    assert (step.get("with") or {}).get("ref") == "${{ github.ref }}", f.name
                    checked.append(f.name)
    assert len(checked) >= 7
