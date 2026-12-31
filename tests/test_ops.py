"""P4: notifications (T-19), healthcheck + System strip data (T-20), housekeeping (T-21). Fakes only, no network."""
import datetime
import json
import pathlib

import pytest
import yaml

from pipeline import runlog
from pipeline.brains import notify
from scripts import healthcheck, housekeeping

ROOT = pathlib.Path(__file__).resolve().parents[1]


def env_of(**values):
    return lambda k: values.get(k, "")


class Post:
    def __init__(self, statuses=None):
        self.calls, self.statuses = [], list(statuses or [])

    def __call__(self, url, data=None, json=None, headers=None):
        self.calls.append({"url": url, "data": data, "json": json, "headers": headers or {}})
        return self.statuses.pop(0) if self.statuses else 200


# ---------------- T-19 notifications ----------------

def test_nothing_is_sent_without_a_secret():
    post = Post()
    assert notify.send("t", "m", env=env_of(), post=post) is None and post.calls == []
    assert notify.configured(env_of()) == []


def test_ntfy_message_shape():
    post = Post()
    assert notify.send("New video ready ✓", "Job x ready", click="https://majenayu.github.io/YASGU/", priority="high", tags=("movie_camera",),
                       env=env_of(NTFY_TOPIC="yasgu_owner-123"), post=post) == "ntfy"
    c = post.calls[0]
    assert c["url"] == "https://ntfy.sh/yasgu_owner-123" and c["data"] == "Job x ready".encode()
    assert c["headers"] == {"Title": "New video ready", "Priority": "4", "Tags": "movie_camera", "Click": "https://majenayu.github.io/YASGU/"}


def test_telegram_is_used_when_ntfy_fails_and_secrets_never_reach_the_log(monkeypatch):
    logged = []
    monkeypatch.setattr(runlog, "log", lambda event, **kw: logged.append((event, kw)))
    post = Post([500, 200])
    env = env_of(NTFY_TOPIC="topic1", TELEGRAM_BOT_TOKEN="123:SECRETTOKEN", TELEGRAM_CHAT_ID="42")
    assert notify.send("Title", "Body", env=env, post=post) == "telegram"
    assert post.calls[1]["url"] == "https://api.telegram.org/bot123:SECRETTOKEN/sendMessage"
    assert post.calls[1]["json"]["chat_id"] == "42" and post.calls[1]["json"]["text"].startswith("Title\nBody")
    text = json.dumps(logged)
    assert "SECRETTOKEN" not in text and "topic1" not in text and ("notify_failed" in text and "notify_sent" in text)


def test_bad_topic_or_network_error_never_raises():
    def boom(*a, **k):
        raise ConnectionError("down")
    assert notify.send("t", "m", env=env_of(NTFY_TOPIC="bad topic/../x"), post=Post()) is None
    assert notify.send("t", "m", env=env_of(NTFY_TOPIC="ok"), post=boom) is None
    assert notify.send("t", "m", env=env_of(NTFY_TOPIC="ok", NTFY_SERVER="http://plain"), post=Post()) is None


def test_pipeline_messages():
    post = Post()
    env = env_of(NTFY_TOPIC="t")
    notify.job_published({"job_id": "j1", "published": ["stickman"], "status": "ready"}, env=env, post=post)
    notify.job_published({"job_id": "j2", "published": [], "status": "needs_attention", "reason": "writer failed"}, env=env, post=post)
    notify.upload_outcome({"status": "uncertain", "job_id": "j1", "director": "stickman"}, env=env, post=post)
    assert notify.upload_outcome({"status": "awaiting_review"}, env=env, post=post) is None
    titles = [c["headers"]["Title"] for c in post.calls]
    assert titles == ["New video ready for your decision", "A new video needs attention", "Check YouTube before doing anything else"]
    assert post.calls[1]["data"] == b"Job j2: writer failed" and post.calls[2]["headers"]["Priority"] == "5"


def test_workflows_pass_notify_secrets_by_env_only():
    for name, job in (("director-make.yml", "publish"), ("director-review.yml", "decide"), ("healthcheck.yml", "health")):
        wf = yaml.safe_load((ROOT / ".github/workflows" / name).read_text(encoding="utf-8"))
        env = wf["jobs"][job]["env"]
        assert env["NTFY_TOPIC"] == "${{ secrets.NTFY_TOPIC }}" and env["TELEGRAM_BOT_TOKEN"] == "${{ secrets.TELEGRAM_BOT_TOKEN }}", name


# ---------------- T-20 healthcheck ----------------

class FakeRouter:
    def __init__(self, health):
        self._h = health

    def health(self):
        return self._h


def _report(groq_error=None, edge=True):
    health = {"groq": {"key": True, "models": ["m1"], "error": groq_error}, "gemini": {"key": False, "models": [], "error": None}}
    return healthcheck.run(router=FakeRouter(health), env=env_of(GROQ_API_KEY="x"), edge=lambda: {"ok": edge},
                           commons=lambda: {"ok": True}, cfg={"models": {}})[0]


def test_forced_provider_outage_is_red_and_fails():
    good = _report()
    assert good["ok"] and all(i["ok"] for i in healthcheck.summarize(good)["items"])
    bad = _report(groq_error="HTTP 503")
    s = healthcheck.summarize(bad)
    assert not bad["ok"] and not s["ok"]
    assert {i["name"]: i["state"] for i in s["items"]} == {"groq": "down", "gemini": "off", "edge_tts": "ok", "commons": "ok"}
    assert "secrets" not in json.dumps(s) and "GROQ" not in json.dumps(s)
    assert not _report(edge=False)["ok"]


def test_healthcheck_main_writes_public_summary_and_exits_1(tmp_path, monkeypatch):
    bad = _report(groq_error="HTTP 503")
    monkeypatch.setattr(healthcheck, "run", lambda: (bad, {"groq": {"key": True, "models": [], "error": "HTTP 503"}}))
    sent = []
    monkeypatch.setattr(notify, "health_failed", lambda s: sent.append(s))
    code = healthcheck.main(["--out", str(tmp_path / "h.json"), "--public", str(tmp_path / "pub.json"), "--notify"])
    assert code == 1 and sent and json.loads((tmp_path / "pub.json").read_text())["items"][0] == {"name": "groq", "kind": "llm", "state": "down", "ok": False}


def test_healthcheck_workflow_fails_visibly_and_commits():
    wf = yaml.safe_load((ROOT / ".github/workflows/healthcheck.yml").read_text(encoding="utf-8"))
    assert "schedule" in wf[True] and "workflow_dispatch" in wf[True]
    steps = wf["jobs"]["health"]["steps"]
    check = next(s for s in steps if s.get("id") == "check")
    assert check.get("continue-on-error") is True and "--public docs/data/health.json" in check["run"]
    assert any("exit 1" in s.get("run", "") and s.get("if") == "steps.check.outcome == 'failure'" for s in steps)
    assert wf["concurrency"]["group"] == "yasgu-state"


# ---------------- T-21 housekeeping ----------------

NOW = datetime.datetime(2026, 12, 31, tzinfo=datetime.timezone.utc)
OLD, NEW = "2026-12-01T00:00:00Z", "2026-12-30T00:00:00Z"
S1, S2 = "a" * 64, "b" * 64


def rel(tag, created=OLD, draft=True, i=[0]):
    i[0] += 1
    return {"id": i[0], "tag_name": tag, "created_at": created, "draft": draft}


def manifest():
    return {"entries": [
        {"job_id": "j1", "director": "stickman", "status": "awaiting_review", "asset_tag": f"preview-j1-stickman-{S2[:12]}"},
        {"job_id": "j1", "director": "realistic_footage", "status": "rejected", "asset_tag": f"preview-j1-realistic_footage-{S1[:12]}"},
        {"job_id": "j2", "director": "stickman", "status": "uncertain", "asset_tag": f"preview-j2-stickman-{S2[:12]}"},
        {"job_id": "j3", "director": "stickman", "status": "rejected", "asset_tag": f"preview-j3-stickman-{S1[:12]}"},
    ]}


def test_prune_plan_rules():
    releases = [
        rel(f"preview-j1-stickman-{S1[:12]}"),              # superseded by a regenerate: delete
        rel(f"preview-j1-stickman-{S2[:12]}"),              # current, awaiting review: keep
        rel(f"preview-j1-realistic_footage-{S1[:12]}"),     # rejected: delete
        rel(f"preview-j2-stickman-{S1[:12]}"),              # older version, but the director is uncertain: keep
        rel(f"preview-j2-stickman-{S2[:12]}"),              # uncertain: keep
        rel(f"preview-j3-stickman-{S1[:12]}", created=NEW),  # rejected but young: keep
        rel(f"preview-j3-stickman-{S2[:12]}", draft=False),  # published release: never
        rel("job-j1"), rel("job-j3"), rel("job-gone"),       # j1 active: keep; j3 only rejected and gone: delete
        rel("voice-audition"), rel("v1.0"),                  # unknown tags: never
    ]
    plan = housekeeping.plan_releases(releases, manifest(), now=NOW)
    got = {r["tag_name"]: why for r, why in plan}
    assert got == {f"preview-j1-stickman-{S1[:12]}": "superseded preview", f"preview-j1-realistic_footage-{S1[:12]}": "rejected preview",
                   "job-j3": "bundle of a finished job", "job-gone": "bundle of a finished job"}


def test_dry_run_deletes_nothing_and_apply_deletes_only_the_plan(tmp_path, monkeypatch, capsys):
    from pipeline import director_remote as remote
    monkeypatch.setattr(remote, "MANIFEST", tmp_path / "previews.json")
    remote.save_manifest(manifest())
    releases = [rel(f"preview-j1-stickman-{S1[:12]}"), rel(f"preview-j1-stickman-{S2[:12]}")]
    deleted = []
    assert housekeeping.main([], releases=releases, delete=deleted.append) == 0
    assert deleted == [] and "would delete release preview-j1-stickman-" in capsys.readouterr().out
    assert housekeeping.main(["--apply"], releases=releases, delete=deleted.append) == 0
    assert [r["tag_name"] for r in deleted] == [f"preview-j1-stickman-{S1[:12]}"]


def test_old_cache_and_logs_are_pruned_only_on_apply(tmp_path, monkeypatch):
    import os
    from pipeline import config, director_remote as remote
    monkeypatch.setattr(remote, "MANIFEST", tmp_path / "previews.json")
    old = pathlib.Path(config.OUTPUT_DIR) / "cache" / "footage" / "x.json"
    fresh = pathlib.Path(config.OUTPUT_DIR) / "cache" / "footage" / "y.json"
    for p in (old, fresh):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{}")
    os.utime(old, (0, 0))
    housekeeping.main([], releases=[])
    assert old.exists()
    housekeeping.main(["--apply"], releases=[], delete=lambda r: None)
    assert not old.exists() and fresh.exists()


def test_housekeeping_workflow_is_dry_run_by_default():
    wf = yaml.safe_load((ROOT / ".github/workflows/housekeeping.yml").read_text(encoding="utf-8"))
    job = wf["jobs"]["prune"]
    assert wf[True]["workflow_dispatch"]["inputs"]["apply"]["default"] is False
    assert "HOUSEKEEPING_APPLY == 'true'" in job["env"]["APPLY"]
    run = job["steps"][-1]["run"]
    assert "--apply" in run and 'if [ "$APPLY" = "true" ]' in run and "${{" not in run
