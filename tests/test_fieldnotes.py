from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from scripts import fieldnotes as f
from scripts.channel_report import inventory


def test_publication_requires_voice_clearance(monkeypatch):
    from pipeline import upload
    item=dict(status="approved",video_url="preview",voice="demo",metadata={"series_key":"film"})
    monkeypatch.setattr(upload.queue,"get",lambda _:item)
    with pytest.raises(PermissionError,match="narration"):
        upload.reserve_for_workflow("a","run")
    with pytest.raises(PermissionError,match="narration"):
        upload.upload_approved("a",reservation="run")
    item["metadata"]["narration_rights"]=dict(commercial_use=True,evidence_reference="receipt",voice="other")
    with pytest.raises(PermissionError):
        upload._check_series_rights(item)
    item["metadata"]["narration_rights"]["voice"]="demo"
    upload._check_series_rights(item)


def test_punctuation_and_offsets():
    assert list(f.cues([dict(word="tennewtons",start=0,end=1)],0,"Ten newtons."))==[(0,1,"Ten newtons.")]
    words=[dict(word=w,start=i,end=i+.5) for i,w in enumerate(["It","s","easy","How"])]
    assert list(f.cues(words,5,"It's easy. How?"))==[(5,7.5,"It's easy."),(8,8.5,"How?")]


@pytest.mark.parametrize("kill,count",[(True,0),(False,1)])
def test_stop(monkeypatch,kill,count):
    monkeypatch.setattr(f.budget,"status",lambda: dict(kill_switch=kill,videos_today=count,daily_video_target=1))
    monkeypatch.setattr(f.queue,"list_items",lambda: pytest.fail("should have stopped"))
    f.schedule()


def test_no_recycling(monkeypatch):
    monkeypatch.setattr(f.budget,"status",lambda: dict(kill_switch=False,videos_today=0,daily_video_target=1))
    monkeypatch.setattr(f.queue,"list_items",lambda: [dict(topic=s[1]) for s in f.STORIES]+[dict(topic=f.TITLE)])
    monkeypatch.setattr(f,"build",lambda key: pytest.fail("duplicate"))
    f.schedule()


def test_review_only(monkeypatch,tmp_path):
    from scripts import daily_render
    b=Mock()
    b.status.return_value=dict(kill_switch=False,videos_today=0,daily_video_target=1)
    guard=Mock()
    b.session.return_value=nullcontext(guard)
    q=Mock()
    q.list_items.return_value=[]
    q.add.return_value={"id":"abc"}
    monkeypatch.setattr(f,"budget",b)
    monkeypatch.setattr(f,"queue",q)
    monkeypatch.setattr(daily_render,"_set_output",Mock())
    (tmp_path/"script.txt").write_text("test")
    monkeypatch.setattr(f,"build",lambda name:(tmp_path,{},35))
    f.schedule()
    guard.check.assert_called_once()
    q.set_status.assert_called_once_with("abc","needs_preview")
    b.add_video.assert_called_once()


def test_inventory_pagination_and_privacy():
    yt=Mock()
    yt.channels().list().execute.return_value={"items":[{"contentDetails":{"relatedPlaylists":{"uploads":"up"}}}]}
    yt.playlistItems().list().execute.side_effect=[
        {"items":[{"contentDetails":{"videoId":"p"}}],"nextPageToken":"two"},
        {"items":[{"contentDetails":{"videoId":"v"}}]}]
    yt.videos().list().execute.side_effect=[
        {"items":[{"status":{"privacyStatus":"private"}}]},
        {"items":[{"status":{"privacyStatus":"public"},"snippet":{"channelId":"c","publishedAt":"2026","title":"Test"},
                   "statistics":{"viewCount":"8"},"contentDetails":{"duration":"PT30S"},"id":"v"}]}]
    assert inventory(yt,"c")=={"v":["Test","2026","PT30S",8,0,0]}
