from pathlib import Path
import pytest
from pipeline import queue, upload, budget

def test_reservation_blocks_other_attempts(tmp_path, monkeypatch):
    f=tmp_path/"v.mp4"; f.write_bytes(b"test")
    item=queue.add("Topic","facts","text",str(f),video_url="https://github.com/example/example/releases/download/example/final.mp4")
    with pytest.raises(PermissionError):
        upload.reserve_for_workflow(item["id"], "run-1")
    queue.set_status(item["id"],"approved")
    upload.reserve_for_workflow(item["id"],"run-1")
    assert queue.get(item["id"])["upload_reservation"]=="run-1"
    with pytest.raises(PermissionError):
        upload.reserve_for_workflow(item["id"], "run-2")
    monkeypatch.setenv("GITHUB_ACTIONS","true")
    with pytest.raises(PermissionError):
        upload.upload_approved(item["id"])
    with pytest.raises(PermissionError):
        upload.upload_approved(item["id"],reservation="run-2")

def test_preview_not_approvable_until_published(tmp_path):
    item=queue.add("Topic","facts","text",str(tmp_path/"v.mp4"))
    queue.set_status(item["id"],"needs_preview")
    with pytest.raises(ValueError):
        queue.set_status(item["id"],"approved")
    queue.update(item["id"],video_url="https://example.com/video")
    queue.set_status(item["id"],"pending_approval")
    assert queue.set_status(item["id"],"approved")["status"]=="approved"

def test_corrupt_kill_switch_blocks():
    budget.KILL_FILE.write_text("invalid")
    with pytest.raises(budget.KillSwitchOn):
        budget.ensure_can_run()

def test_cloud_mutations_share_concurrency():
    import yaml
    root=Path(__file__).resolve().parents[1]/".github/workflows"
    for name in ("daily-render.yml","upload-approved.yml","sync-views.yml","queue-action.yml","cloud-control.yml"):
        assert yaml.safe_load((root/name).read_text())["concurrency"]["group"]=="yasgu-state"
    t=(root/"upload-approved.yml").read_text()
    assert t.index("--reserve-run") < t.index("git push") < t.index("--reservation")

def test_wikimedia_fallback_filters_license_and_geometry(monkeypatch):
    from pipeline import stock
    def file(i, license_name, w=1080, h=1920):
        return {"pageid":i,"title":"File:test.webm","imageinfo":[{"mime":"video/webm",
            "url":"https://upload.wikimedia.org/example/test.webm","descriptionurl":"https://commons.wikimedia.org/wiki/File:test.webm",
            "width":w,"height":h,"size":1000,"extmetadata":{"LicenseShortName":{"value":license_name}}}]}
    class Response:
        def raise_for_status(self): pass
        def json(self): return {"query":{"pages":[file(1,"CC0"),file(2,"CC BY-SA 4.0"),file(3,"Public domain",640,480),file(4,"Public domain",3840,2160)]}}
    monkeypatch.setattr(stock,"_get",lambda *a,**kw: Response())
    rows=stock.search_wikimedia("nature")
    assert [r["id"] for r in rows]==[1,4] and rows[1]["safe_crop"]
    assert stock.pick_best([rows[1]])["id"]==4


def test_with_credits_lists_creator_license_and_source_only_once():
    from pipeline import metadata
    credit={"source":"wikimedia","creator":"Test Author","title":"Sea video","page_url":"https://commons.wikimedia.org/wiki/File:Sea.webm","license":"CC BY 4.0","license_url":"https://creativecommons.org/licenses/by/4.0/"}
    item={"topic":"Ocean","niche":"facts","script":"Water","source_credits":[credit,credit]}
    value=metadata.for_item(item); item["metadata"]=value
    desc=metadata.for_item(item)["description"]
    assert desc.count("Footage credits:")==1 and desc.count("Test Author")==1 and "CC BY 4.0" in desc and "Edited/cropped" in desc


def test_preflight_retries_another_topic(monkeypatch):
    import sys
    from pathlib import Path
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
    import daily_render as d
    class Guard:
        def check(self): pass
    first={"topic":"Unavailable","script":"First","scenes":["bad"],"source":"builtin"}
    monkeypatch.setattr(d,"_clip_for_scene",lambda query,topic,exclude=None: None if query=="bad" else {"url":"https://example.com/"+query})
    candidate,clips=d._choose_renderable_script(first,"facts","en",Guard())
    assert candidate["topic"]!="Unavailable" and len(clips)==len(candidate["scenes"])


def test_keyless_cloud_uses_original_art(monkeypatch):
    import sys
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
    import daily_render as d
    monkeypatch.setenv("GITHUB_ACTIONS","true")
    monkeypatch.delenv("PEXELS_API_KEY",raising=False)
    monkeypatch.delenv("PIXABAY_API_KEY",raising=False)
    monkeypatch.setattr(d,"_clip_for_scene",lambda *a,**kw: pytest.fail("No stock calls needed"))
    class Guard:
        def check(self): pass
    data={"topic":"A test","scenes":["ocean wave","a book"]}
    clips=d._preflight_clips(data,Guard())
    assert len(clips)==2 and all(c["source"]=="original_motion_graphic" for c in clips)

def test_original_motion_scene(tmp_path):
    from pipeline import graphics,quality,metadata
    m=graphics.descriptor("phone shopping","Smart shopping",0)
    out=graphics.make_scene(m,tmp_path/"original.mp4",2)
    assert quality.check_clip(out,need_duration=2,meta=m)["pass"]
    desc=metadata.with_credits({"description":"A video"},[m])["description"]
    assert "original animated illustrations" in desc


def test_narration_fit_retimes_word_boundaries(tmp_path):
    import json
    from pipeline import voice, config, render
    path = tmp_path / "voice.mp3"
    render._run([config.ffmpeg_bin(), "-y", "-hide_banner", "-loglevel", "error",
                 "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", "7",
                 "-c:a", "libmp3lame", str(path)])
    voice.words_path_for(path).write_text(json.dumps([{"word": "test", "start": 1.0, "end": 2.0}]))
    before = render.duration(path)
    assert 9 <= voice.fit_duration(path, 9, 11) <= 11
    words = voice.load_words(path)
    assert abs(words[0]["start"] - 10 / before) < .01
    assert abs(words[0]["end"] - 20 / before) < .01
