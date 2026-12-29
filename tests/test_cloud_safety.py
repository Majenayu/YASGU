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
