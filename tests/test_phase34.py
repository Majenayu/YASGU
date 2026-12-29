"""Phase 3 + 4 tests: niche choice by views, test queue, mid-run kill/budget stop, secrets guard, PWA files, workflows."""
import datetime
import json
import pathlib
import subprocess
import sys

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pipeline import budget, config, niche, queue, upload  # noqa: E402


def _uploaded(niche_name, vid, views):
    it = queue.add("T " + vid, niche_name, "s", "x.mp4")
    queue.set_status(it["id"], "approved")
    queue.mark_uploaded(it["id"], vid)
    queue.record_views(niche_name, vid, views)
    return it


def test_niche_testing_phase_picks_least_tested():
    cfg = config.load()
    for n in cfg["niches_test"][:-1]:
        for k in range(2):
            _uploaded(n, f"{n[:3]}{k}xxxxxxxx"[:11].ljust(11, "x"), 10)
    pick, reason = niche.pick_niche(cfg=cfg)
    assert pick == cfg["niches_test"][-1] and "testing" in reason


def test_niche_winner_by_average_views_after_testing():
    cfg = dict(config.load())
    cfg["niche_strategy"] = {"min_videos_per_niche": 1, "explore_ratio": 0.0}
    for k, n in enumerate(cfg["niches_test"]):
        _uploaded(n, f"vid{k}xxxxxxx"[:11], 100 if n == "money" else 5)
    pick, reason = niche.pick_niche(today=datetime.date(2026, 1, 5), cfg=cfg)
    assert pick == "money" and "winner" in reason


def test_test_queue_is_separate_and_never_uploads(tmp_path, monkeypatch):
    real = queue.FILE
    queue.add("Real", "facts", "s", "x.mp4")
    queue.set_test_mode(True)
    try:
        assert queue.FILE.name == "test_queue.json" and queue.FILE.parent == real.parent
        t = queue.add("Test item", "facts", "s", "x.mp4")
        assert t["test"] is True
        queue.set_status(t["id"], "approved")
        monkeypatch.setattr(upload, "_youtube_service", lambda client_secret=None: (_ for _ in ()).throw(AssertionError("no upload")))
        with pytest.raises(PermissionError, match="test item"):
            upload.upload_approved(t["id"])
    finally:
        queue.set_test_mode(False)
    assert queue.FILE == real and [i["topic"] for i in queue.list_items()] == ["Real"]


def test_budget_checkpoint_stops_mid_run_on_kill_switch():
    with pytest.raises(budget.KillSwitchOn):
        with budget.session("t") as guard:
            guard.check()
            budget.set_kill(True)
            guard.check()
    budget.set_kill(False)


def test_budget_checkpoint_stops_when_limit_hit(monkeypatch):
    monkeypatch.setattr(budget, "_limit_seconds", lambda cfg=None: 100)
    budget.add(99)
    with pytest.raises(budget.BudgetExceeded):
        with budget.session("t") as guard:
            import time
            real = time.monotonic
            monkeypatch.setattr(time, "monotonic", lambda: real() + 5)
            guard.check()


def test_daily_config_rules():
    cfg = config.load()
    assert cfg["daily_video_target"] == 1 and cfg["daily_run_limit_hours"] == 5
    v = cfg["video"]
    assert (v["width"], v["height"], v["min_seconds"], v["max_seconds"], v["hook_seconds"]) == (1080, 1920, 45, 55, 2)
    assert v["watermark_text"] == "awesomecontents" and cfg["upload"]["require_approval"] is True
    assert {"hi", "en"} <= set(cfg["languages"]) and len(cfg["sources"]) >= 3
    lang, gender, voice = config.today_voice_language(cfg)
    assert voice in cfg["voices"].values()


def test_check_secrets_clean_and_detects(tmp_path):
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "check_secrets.py")], capture_output=True, text=True)
    assert r.returncode == 0 and "clean" in r.stdout
    sys.path.insert(0, str(ROOT / "scripts"))
    import check_secrets
    assert check_secrets.BAD_NAMES.search("client_secret.json")
    assert check_secrets.BAD_NAMES.search("data/youtube_token.json")
    assert not check_secrets.BAD_NAMES.search(".env.example") or ".env.example" in check_secrets.ALLOWED_NAMES
    assert check_secrets.RULES["google oauth client secret"].search("GOC" + "SPX-abcdefghij123456")


def test_secret_files_are_git_ignored():
    for f in ("client_secret.json", "data/youtube_token.json", ".env", "queue/test_queue.json", "output/x/final.mp4"):
        r = subprocess.run(["git", "check-ignore", "-q", f], cwd=ROOT)
        assert r.returncode == 0, f"{f} must be gitignored"


def test_workflows_cover_cloud_pipeline_and_use_secrets_only():
    wf = ROOT / ".github" / "workflows"
    names = {p.name for p in wf.glob("*.yml")}
    assert {"daily-render.yml", "upload-approved.yml", "sync-views.yml", "deploy-pages.yml", "queue-action.yml"} <= names
    for p in wf.glob("*.yml"):
        text = p.read_text(encoding="utf-8")
        yaml.safe_load(text)
        assert "AIza" not in text and "GOCSPX" not in text
    deploy = yaml.safe_load((wf / "deploy-pages.yml").read_text(encoding="utf-8"))
    on = deploy.get(True) or deploy.get("on")
    assert "workflow_run" in on and "push" in on
    # approval is required: upload workflow is manual only
    up = yaml.safe_load((wf / "upload-approved.yml").read_text(encoding="utf-8"))
    assert "schedule" not in (up.get(True) or up.get("on"))


def test_pwa_files():
    m = json.loads((ROOT / "docs" / "manifest.json").read_text(encoding="utf-8"))
    assert m["display"] == "standalone" and len(m["icons"]) >= 2
    for icon in m["icons"]:
        assert (ROOT / "docs" / icon["src"]).exists()
    assert (ROOT / "docs" / "sw.js").exists() and (ROOT / "docs" / ".nojekyll").exists()


def test_queue_action_script(tmp_path):
    sys.path.insert(0, str(ROOT / "scripts"))
    import queue_action
    it = queue.add("T", "facts", "s", "x.mp4")
    assert queue_action.STATUS_FOR["approve"] == "approved"
    queue.set_status(it["id"], "approved")
    assert queue.get(it["id"])["status"] == "approved"