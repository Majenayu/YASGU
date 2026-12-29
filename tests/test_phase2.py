"""Phase 2 + 3 tests: dashboard routes, YouTube token reuse, private upload body, views per niche sync."""
import importlib.util
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline import budget, queue, upload  # noqa: E402



@pytest.fixture
def dash(tmp_path):
    from fastapi.testclient import TestClient
    spec = importlib.util.spec_from_file_location("yasgu_dashboard_under_test", ROOT / "dashboard" / "app.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    video = tmp_path / "v.mp4"
    video.write_bytes(b"fakevideo")
    a = queue.add("Ocean <b>facts</b>", "facts", "script text", str(video))
    b = queue.add("Money tip", "money", "script", str(video))
    queue.set_status(b["id"], "approved")
    return TestClient(mod.app), a["id"], b["id"], mod


def test_index_is_no_cache_and_has_both_navs(dash):
    c, a, b, mod = dash
    r = c.get("/")
    assert r.status_code == 200 and "no-store" in r.headers["cache-control"]
    version = __import__("re").search(r'const VERSION = "([0-9]+)"', (ROOT / "docs" / "app.js").read_text(encoding="utf-8")).group(1)
    assert 'id="nav-side"' in r.text and 'id="nav-bottom"' in r.text and f"app.js?v={version}" in r.text
    js = c.get("/app.js")
    assert js.status_code == 200 and "no-store" in js.headers["cache-control"]
    for act in ("approve", "reject", "regenerate", "upload", "link", "sync", "killtoggle"):
        assert f'"{act}"' in js.text or f"'{act}'" in js.text or act in js.text


def test_state_and_routes(dash):
    c, a, b, mod = dash
    s = c.get("/api/state").json()
    assert s["mode"] == "local" and len(s["items"]) == 2 and "budget" in s
    assert c.get("/api/health").json()["ok"] is True
    assert c.get("/api/queue").status_code == 200 and c.get("/api/niches").status_code == 200
    assert c.get(f"/preview/{a}").status_code == 200 and c.get("/preview/nope").status_code == 404


def test_approve_reject_regenerate_and_clear_errors(dash):
    c, a, b, mod = dash
    assert c.post(f"/api/items/{a}/approve").json()["ok"] is True
    assert queue.get(a)["status"] == "approved"
    assert c.post(f"/api/items/{a}/reject").json()["ok"] is True
    r = c.post(f"/api/items/{a}/approve")
    assert r.status_code == 400 and r.json()["ok"] is False and "Cannot change status" in r.json()["error"]
    assert c.post("/api/items/zzzz/approve").status_code == 400


def test_kill_route_and_state(dash):
    c, a, b, mod = dash
    assert c.post("/api/kill", json={"on": True}).json()["budget"]["kill_switch"] is True
    assert c.get("/api/state").json()["budget"]["kill_switch"] is True
    assert c.post("/api/kill", json={"on": False}).json()["budget"]["kill_switch"] is False


def test_upload_unapproved_refused_and_link_never_uploads(dash, monkeypatch):
    c, a, b, mod = dash
    monkeypatch.setattr(upload, "_youtube_service", lambda client_secret=None: (_ for _ in ()).throw(AssertionError("no upload")))
    r = c.post(f"/api/items/{a}/upload")
    assert r.status_code == 400 and "approved" in r.json()["error"]
    r = c.post(f"/api/items/{b}/link", json={"youtube_id": "https://youtu.be/itHcl1xF9tg"})
    assert r.json()["ok"] is True and queue.get(b)["youtube_video_id"] == "itHcl1xF9tg"
    assert c.post(f"/api/items/{b}/link", json={"youtube_id": ""}).status_code == 400
    r = c.post(f"/api/items/{b}/upload")
    assert r.status_code == 400 and "already uploaded" in r.json()["error"]


def test_sync_views_route(dash, monkeypatch):
    c, a, b, mod = dash
    monkeypatch.setattr(upload, "sync_all_views", lambda: {"updated": 0, "results": []})
    assert c.post("/api/sync_views").json()["ok"] is True

def _fake_yt(calls, list_items=None):
    class Req:
        def __init__(self, kind, kwargs):
            self.kind, self.kwargs = kind, kwargs

        def execute(self):
            if self.kind == "list":
                wanted = [x for x in str(self.kwargs.get("id", "")).split(",") if x]
                data = list_items or {}
                return {"items": [{"id": vid, "statistics": {"viewCount": str(data[vid])}}
                                  for vid in wanted if vid in data]}
            raise AssertionError("unexpected execute")

        def next_chunk(self):
            return None, {"id": "YTID"}

    class Videos:
        def insert(self, **kw):
            calls.append(("insert", kw))
            return Req("insert", kw)

        def list(self, **kw):
            calls.append(("list", kw))
            return Req("list", kw)

    class YT:
        def videos(self):
            return Videos()

    return YT()


def test_get_creds_reuses_saved_token(tmp_path, monkeypatch):
    monkeypatch.setattr(upload, "TOKEN_FILE", tmp_path / "youtube_token.json")
    upload.TOKEN_FILE.write_text(
        '{"token":"t","refresh_token":"r","token_uri":"https://oauth2.googleapis.com/token",'
        '"client_id":"cid","client_secret":"cs","scopes":["https://www.googleapis.com/auth/youtube.upload",'
        '"https://www.googleapis.com/auth/youtube.readonly"],"expiry":"2999-01-01T00:00:00Z"}',
        encoding="utf-8",
    )
    creds = upload._get_creds(tmp_path / "missing_client_secret.json")
    assert creds.valid and creds.token == "t"


def test_get_creds_missing_token_and_secret_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(upload, "TOKEN_FILE", tmp_path / "none.json")
    with pytest.raises(RuntimeError, match="client secret file not found"):
        upload._get_creds(tmp_path / "client_secret.json")


def test_upload_public_after_approval_body(tmp_path, monkeypatch):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"fakevideo")
    calls = []
    monkeypatch.setattr(upload, "_youtube_service", lambda client_secret=None: _fake_yt(calls))
    vid = upload.upload_private(video, "My title", "My description", tags=["facts", "shorts"], made_for_kids=True)
    assert vid == "YTID"
    kind, kw = calls[0]
    assert kind == "insert"
    assert kw["body"]["status"]["privacyStatus"] == "public"  # channel rule: upload public after approval
    assert kw["body"]["status"]["selfDeclaredMadeForKids"] is True
    assert kw["body"]["snippet"]["title"] == "My title"
    assert kw["body"]["snippet"]["tags"] == ["facts", "shorts"]
    assert kw["body"]["snippet"]["categoryId"] == "22"
    assert kw["media_body"].chunksize() == 1024 * 1024


def test_sync_all_views_records_per_niche(tmp_path, monkeypatch):
    monkeypatch.setattr(queue, "FILE", tmp_path / "queue.json")
    monkeypatch.setattr(queue, "VIEWS_FILE", tmp_path / "views.json")
    video = tmp_path / "v.mp4"
    video.write_bytes(b"fakevideo")
    a = queue.add("facts 1", "facts", "s", str(video))
    b = queue.add("money 1", "money", "s", str(video))
    queue.set_status(a["id"], "approved")
    queue.set_status(b["id"], "approved")
    queue.mark_uploaded(a["id"], "vidA")
    queue.mark_uploaded(b["id"], "vidB")
    calls = []
    fake = _fake_yt(calls, list_items={"vidA": 250, "vidB": 900})
    monkeypatch.setattr(upload, "_youtube_service", lambda client_secret=None: fake)
    res = upload.sync_all_views()
    assert res["updated"] == 2
    assert calls[0][0] == "list" and calls[0][1]["part"] == "statistics" and "vidA" in calls[0][1]["id"]
    stats = {r["niche"]: r["total_views"] for r in queue.niche_stats()}
    assert stats == {"money": 900, "facts": 250}
    assert queue.get(a["id"])["views"] == 250
    single = upload.fetch_views(b["id"])
    assert single["views"] == 900 and single["niche_total"] == 900
    with pytest.raises(ValueError):
        upload.fetch_views(queue.add("x", "facts", "s", str(video))["id"])