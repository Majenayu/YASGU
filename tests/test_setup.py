import sys, pathlib, json
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
from pipeline.config import load, today_voice_language, today_niche
from pipeline.budget import status, can_run
from pipeline.queue import add, list_items, set_status
def test_config():
    c=load(); assert c["daily_video_target"]==1; assert c["daily_run_limit_hours"]==5
    assert c["upload"]["require_approval"] is True
def test_voice_random_daily():
    lang,gender,voice=today_voice_language(); assert lang in ("hi","en"); assert gender in ("male","female"); assert voice
def test_niche():
    assert today_niche() in load()["niches_test"]
def test_budget():
    s=status(); assert s["limit_seconds"]==18000
def test_queue_approval():
    item=add("test topic","facts","test script","output/test.mp4")
    assert item["status"]=="pending_approval"
    set_status(item["id"],"approved")
    assert any(i["id"]==item["id"] and i["status"]=="approved" for i in list_items())
