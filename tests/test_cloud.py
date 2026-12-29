"""Cloud pack tests: safe link-existing id, needs_link_check timeout recovery, duplicate guard,
metadata in upload, script bank, watermark, thumbnail, dashboard data export, workflows present."""
import importlib.util
import json
import pathlib
import subprocess
import sys

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline import budget, config, metadata, queue, render, script, thumbnail, upload  # noqa: E402


# ---------- safe link existing YouTube id ----------

def test_link_existing_accepts_id_and_url_and_locks_item(tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    item = queue.add("Topic", "facts", "script", str(video))
    queue.set_status(item["id"], "approved")
    linked = queue.link_existing(item["id"], "https://youtu.be/dQw4w9WgXcQ")
    assert linked["youtube_video_id"] == "dQw4w9WgXcQ"
    assert linked["status"] == "uploaded_private"
    assert linked["link_source"] == "manual"
    assert linked["youtube_url"] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    # Linking again with the same id is harmless; a different id is refused.
    assert queue.link_existing(item["id"], "dQw4w9WgXcQ")["youtube_video_id"] == "dQw4w9WgXcQ"
    with pytest.raises(ValueError, match="already linked"):
        queue.link_existing(item["id"], "aaaaaaaaaaa")
    with pytest.raises(ValueError, match="not valid"):
        queue.link_existing(item["id"], "not a link")
    # Upload guard blocks linked items
    with pytest.raises(RuntimeError, match="already uploaded"):
        upload.upload_approved(item["id"])


def test_link_existing_works_on_needs_link_check_item(tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    item = queue.add("Topic", "facts", "script", str(video))
    queue.set_status(item["id"], "approved")
    queue.mark_needs_link_check(item["id"], "reply lost")
    assert queue.get(item["id"])["status"] == "needs_link_check"
    linked = queue.link_existing(item["id"], "https://www.youtube.com/shorts/AbCdEfGhIjK")
    assert linked["youtube_video_id"] == "AbCdEfGhIjK" and linked["status"] == "uploaded_private"


# ---------- duplicate guard + timeout recovery ----------

class _TimeoutReq:
    def __init__(self):
        self.calls = 0

    def next_chunk(self):
        self.calls += 1
        raise TimeoutError("timed out")


class _TimeoutYT:
    def videos(self):
        outer = self

        class Videos:
            def insert(self, **kw):
                return _TimeoutReq()

        return Videos()


class _OkYT:
    """Fake YouTube: records insert body + thumbnail set."""

    def __init__(self, calls):
        self.calls = calls

    def videos(self):
        calls = self.calls

        class Req:
            def next_chunk(self):
                return None, {"id": "OKVID123456"}

        class Videos:
            def insert(self, **kw):
                calls.append(("insert", kw))
                return Req()

        return Videos()

    def thumbnails(self):
        calls = self.calls

        class T:
            def set(self, **kw):
                calls.append(("thumbnail", kw))

                class R:
                    def execute(self):
                        return {"items": [{"default": {"url": "x"}}]}

                return R()

        return T()


def test_upload_timeout_marks_needs_link_check_and_never_uploads_again(tmp_path, monkeypatch):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"fakevideo")
    thumb = tmp_path / "t.jpg"
    thumb.write_bytes(b"fakejpg")
    item = queue.add("Topic", "facts", "script", str(video), thumbnail_path=str(thumb))
    queue.set_status(item["id"], "approved")
    monkeypatch.setattr(upload, "_sleep", lambda s: None)
    monkeypatch.setattr(upload, "_youtube_service", lambda client_secret=None: _TimeoutYT())
    with pytest.raises(upload.UploadUncertain):
        upload.upload_approved(item["id"])
    after = queue.get(item["id"])
    assert after["status"] == "needs_link_check"
    assert after["youtube_video_id"] is None
    assert "reply" in (after["upload_note"] or "").lower() or "lost" in (after["upload_note"] or "").lower()
    # Second attempt must be refused, no upload attempted.
    monkeypatch.setattr(upload, "_youtube_service", lambda client_secret=None: (_ for _ in ()).throw(AssertionError("must not upload again")))
    with pytest.raises(RuntimeError, match="needs link check"):
        upload.upload_approved(item["id"])


def test_upload_approved_uses_metadata_public_tags_kids_flag_and_thumbnail(tmp_path, monkeypatch):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"fakevideo")
    thumb = tmp_path / "t.jpg"
    thumb.write_bytes(b"fakejpg")
    meta = metadata.build_metadata("Why Penguins Huddle", "kids", "Penguins hug to stay warm.", "en")
    item = queue.add("Why Penguins Huddle", "kids", "Penguins hug to stay warm.", str(video),
                     thumbnail_path=str(thumb), metadata=meta)
    queue.set_status(item["id"], "approved")
    calls = []
    monkeypatch.setattr(upload, "_youtube_service", lambda client_secret=None: _OkYT(calls))
    res = upload.upload_approved(item["id"])
    assert res["youtube_video_id"] == "OKVID123456" and res["privacy"] == "public"
    kind, kw = calls[0]
    body = kw["body"]
    assert kind == "insert"
    assert body["status"]["privacyStatus"] == "public"
    assert body["status"]["selfDeclaredMadeForKids"] is True
    assert body["snippet"]["title"].endswith("#Shorts")
    assert "awesomecontents" in body["snippet"]["description"]
    assert "#kids" in body["snippet"]["description"]
    assert "kids" in body["snippet"]["tags"] and "awesomecontents" in body["snippet"]["tags"]
    assert body["snippet"]["categoryId"] == "22"
    assert ("thumbnail", {"videoId": "OKVID123456"}) in [(k, {kk: vv for kk, vv in v.items() if kk != "media_body"}) for k, v in calls if k == "thumbnail"]
    after = queue.get(item["id"])
    assert after["status"] == "uploaded_private" and after["youtube_video_id"] == "OKVID123456"
    assert after["privacy"] == "public"
    assert after["views"] is None


def test_metadata_everywhere_for_item():
    meta = metadata.for_item({"topic": "Ocean Facts", "niche": "facts", "script": "s", "language": "hi"})
    assert meta["title"] == "Ocean Facts #Shorts"
    assert meta["hashtags"] and meta["hashtags"][0] == "#facts" and "#awesomecontents" in meta["hashtags"]
    assert meta["watermark"] == "awesomecontents"
    assert meta["made_for_kids"] is False
    kids = metadata.for_item({"topic": "T", "niche": "kids", "script": "s"})
    assert kids["made_for_kids"] is True


# ---------- script bank ----------

def test_builtin_scripts_cover_all_niches_and_languages():
    cfg = config.load()
    langs = cfg["languages"]
    for lang in langs:
        for niche in cfg["niches_test"]:
            assert script.BUILTIN[lang][niche], (lang, niche)
            data = script.get_daily_script(niche, lang, use_llm=False)
            assert data["source"] == "builtin"
            assert data["topic"] and len(data["scenes"]) >= 5
            words = len(data["script"].split())
            assert 70 <= words <= 140, (lang, niche, words)
            assert data["niche"] == niche and data["language"] == lang


def test_builtin_pick_avoids_used_topic():
    a = script.builtin_script("facts", "en")
    from pipeline import topic_rules
    topic_rules.mark_used(a["topic"])
    b = script.builtin_script("facts", "en")
    assert b["topic"] != a["topic"]


# ---------- watermark + thumbnail ----------

def test_watermark_filter_text_and_position():
    f = render.watermark_filter("awesomecontents")
    assert f.startswith("drawtext=text='awesomecontents'")
    assert "x=w-tw-" in f and "y=" in f  # top right corner, away from bottom captions
    assert render.watermark_filter("   ") == ""


def _ff(*args):
    subprocess.run([config.ffmpeg_bin(), "-y", "-hide_banner", "-loglevel", "error", *args], check=True,
                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def test_render_with_watermark_and_thumbnail(tmp_path):
    clip = tmp_path / "c.mp4"
    _ff("-f", "lavfi", "-i", "testsrc2=size=1080x1920:rate=30:duration=1.2",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(clip))
    audio = tmp_path / "a.mp3"
    _ff("-f", "lavfi", "-i", "sine=frequency=440:duration=1.2", "-c:a", "libmp3lame", str(audio))
    srt = tmp_path / "c.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello world\n\n", encoding="utf-8")
    out = tmp_path / "out.mp4"
    res = render.render([clip], audio, srt, out, durations=[1.1], min_seconds=0.8, max_seconds=2.0,
                        watermark_text="awesomecontents")
    assert out.exists() and res["duration"] > 0.5
    th = thumbnail.make_thumbnail(out, tmp_path / "thumb.jpg", "WIN YOUR FIRST HOUR", watermark="awesomecontents")
    assert pathlib.Path(th["thumbnail_path"]).exists() and th["width"] == 1080 and th["height"] == 1920
    from PIL import Image
    img = Image.open(th["thumbnail_path"])
    assert img.size == (1080, 1920)


# ---------- dashboard data export ----------

def test_export_dashboard_data_hides_local_paths_and_secrets(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("yasgu_export_under_test", ROOT / "scripts" / "export_dashboard_data.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "DATA_DIR", tmp_path / "docs_data")
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    item = queue.add("Win Your First Hour", "motivation", "script text", str(video))
    res = mod.export_all()
    assert res["items"] == 1
    data = json.loads((tmp_path / "docs_data" / "queue.json").read_text(encoding="utf-8"))
    assert data[0]["id"] == item["id"] and data[0]["metadata"]["title"].endswith("#Shorts")
    blob = json.dumps(data)
    assert str(tmp_path) not in blob and "youtube_token" not in blob and "client_secret" not in blob
    assert json.loads((tmp_path / "docs_data" / "config.json").read_text(encoding="utf-8"))["channel_name"] == "awesomecontents"
    assert (tmp_path / "docs_data" / "budget.json").exists()
    assert (tmp_path / "docs_data" / "niches.json").exists()


# ---------- repo pack: workflows valid + no secrets tracked ----------

def test_workflows_exist_and_parse():
    wf_dir = ROOT / ".github" / "workflows"
    names = {p.name for p in wf_dir.glob("*.yml")}
    assert {"daily-render.yml", "upload-approved.yml", "sync-views.yml", "deploy-pages.yml"} <= names
    for p in wf_dir.glob("*.yml"):
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
        assert "jobs" in data, p.name
    daily = yaml.safe_load((wf_dir / "daily-render.yml").read_text(encoding="utf-8"))
    job = daily["jobs"]["render"]
    assert job["timeout-minutes"] == 60
    ups = yaml.safe_load((wf_dir / "upload-approved.yml").read_text(encoding="utf-8"))
    assert "link_youtube_id" in ups[True]["workflow_dispatch"]["inputs"]
    assert "workflow_dispatch" in ups[True] or "workflow_dispatch" in ups.get("on", {})
    # Daily workflow must not contain any upload call
    daily_text = (wf_dir / "daily-render.yml").read_text(encoding="utf-8").lower()
    assert "upload_approved" not in daily_text and "youtube_token" not in daily_text


def test_gitignore_blocks_secrets_and_media():
    text = (ROOT / ".gitignore").read_text(encoding="utf-8")
    for pat in (".env", "client_secret.json", "data/youtube_token.json", "*.mp4"):
        assert pat in text


class _FlakyReq:
    """Fails twice with a timeout, then completes. Position is kept, like the real resumable request."""
    def __init__(self):
        self.n = 0
    def next_chunk(self):
        self.n += 1
        if self.n <= 2:
            raise TimeoutError("The write operation timed out")
        return None, {"id": "RETRYVID123"}


class _FlakyYT(_OkYT):
    def videos(self):
        req = _FlakyReq()
        class Videos:
            def insert(self, **kw):
                return req
        return Videos()


def test_upload_retries_timeouts_and_saves_id_before_thumbnail(tmp_path, monkeypatch):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"fakevideo")
    item = queue.add("Topic", "facts", "script", str(video))
    queue.set_status(item["id"], "approved")
    monkeypatch.setattr(upload, "_sleep", lambda s: None)
    monkeypatch.setattr(upload, "_youtube_service", lambda client_secret=None: _FlakyYT([]))
    res = upload.upload_approved(item["id"])
    assert res["youtube_video_id"] == "RETRYVID123"
    assert queue.get(item["id"])["status"] == "uploaded_private"


def test_upload_locks_item_and_interrupted_upload_needs_link_check(tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"fakevideo")
    item = queue.add("Topic", "facts", "script", str(video))
    queue.set_status(item["id"], "approved")
    queue.mark_uploading(item["id"])
    assert queue.get(item["id"])["status"] == "uploading"
    with pytest.raises(RuntimeError, match="already uploading"):
        upload.upload_approved(item["id"])
    assert queue.get(item["id"])["status"] == "needs_link_check"


def test_failed_upload_before_any_byte_returns_to_approved_with_message(tmp_path, monkeypatch):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"fakevideo")
    item = queue.add("Topic", "facts", "script", str(video))
    queue.set_status(item["id"], "approved")
    def boom(client_secret=None):
        raise RuntimeError("YouTube client secret file not found")
    monkeypatch.setattr(upload, "_youtube_service", boom)
    with pytest.raises(RuntimeError):
        upload.upload_approved(item["id"])
    after = queue.get(item["id"])
    assert after["status"] == "approved" and "client secret" in after["upload_error"]