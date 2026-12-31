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
    for name in ("upload-approved.yml","sync-views.yml","cloud-control.yml","director-review.yml","director-regenerate.yml","director-thumbnail.yml","healthcheck.yml","housekeeping.yml"):
        assert yaml.safe_load((root/name).read_text())["concurrency"]["group"]=="yasgu-state"
    t=(root/"upload-approved.yml").read_text()
    assert t.index("--reserve-run") < t.index("git push") < t.index("--reservation")



def test_with_credits_lists_creator_license_and_source_only_once():
    from pipeline import metadata
    credit={"source":"wikimedia","creator":"Test Author","title":"Sea video","page_url":"https://commons.wikimedia.org/wiki/File:Sea.webm","license":"CC BY 4.0","license_url":"https://creativecommons.org/licenses/by/4.0/"}
    item={"topic":"Ocean","niche":"facts","script":"Water","source_credits":[credit,credit]}
    value=metadata.for_item(item); item["metadata"]=value
    desc=metadata.for_item(item)["description"]
    assert desc.count("Footage credits:")==1 and desc.count("Test Author")==1 and "CC BY 4.0" in desc and "Edited/cropped" in desc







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
