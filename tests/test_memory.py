"""T-22 Memory brain: style bandit, exemplar picker in the Writer and Packaging prompts, stats collector, sync-views hook."""
import datetime
import json
import random

import pytest

from pipeline import queue
from pipeline.brains import memory, packaging, writer
from pipeline.brains.core import AgentError
from test_brains_planner import brief_script, ctx  # noqa: F401
from test_brains_p3 import _built, made  # noqa: F401

NOW = datetime.datetime(2027, 1, 20, tzinfo=datetime.timezone.utc)


def rec(i, hook_style, views, **kw):
    return {"youtube_video_id": f"v{i}", "styles": {"hook": hook_style, "title": "question", "thumb_layout": "subject_left"},
            "hook": f"hook {i}", "title": f"title {i}", "views_48h": None, "views_7d": views, **kw}


def test_bandit_explores_until_there_is_enough_signal():
    few = [rec(i, "number", 1000) for i in range(memory.MIN_SIGNAL - 1)]
    rng = random.Random(1)
    picks = [memory.choose("hook", rng, few) for _ in range(200)]
    assert all(how == "explore" for _, how in picks)
    assert {a for a, _ in picks} == set(memory.ARMS["hook"])


def test_bandit_exploits_the_best_arm_with_epsilon_0_2():
    records = [rec(i, "number", 900) for i in range(15)] + [rec(100 + i, "question", 100) for i in range(15)]
    rng = random.Random(7)
    picks = [memory.choose("hook", rng, records) for _ in range(2000)]
    explore = sum(1 for _, how in picks if how == "explore") / len(picks)
    assert 0.17 < explore < 0.23
    assert all(a == "number" for a, how in picks if how == "exploit")
    assert memory.choose("hook", random.Random(3), records) == memory.choose("hook", random.Random(3), records)  # seeded


def test_styles_are_recorded_in_the_trace(ctx):  # noqa: F811
    s = memory.styles_for(ctx, [])
    assert set(s) == set(memory.ARMS) and all(s[d] in memory.ARMS[d] for d in s)
    assert sum(1 for t in ctx.trace if t["slot"] == "style_bandit") == 3


def test_exemplar_picker_returns_top_hooks_by_views():
    records = [rec(i, "number", v) for i, v in enumerate([5, 50, 500, 20, 1, 300, 9])] + [rec(99, "story", None)]
    assert memory.exemplars("hook", records) == ["hook 2", "hook 5", "hook 1", "hook 3", "hook 6"]
    assert memory.exemplars("title", []) == []


class Capture:
    def __init__(self):
        self.prompts = []

    def complete(self, ctx, brain, slot, task, messages, schema=None, validator=None, exclude=()):
        self.prompts.append((brain, slot, " ".join(m["content"] for m in messages)))
        raise AgentError("unavailable", "fake")

    def complete_judge(self, ctx, brain, slot, messages, schema=None, validator=None, avoid=None):
        return self.complete(ctx, brain, slot, "judge", messages)

    def winner(self, ctx, brain, slot):
        return None


def test_few_shot_exemplars_appear_in_the_writer_prompts(ctx, brief_script):  # noqa: F811
    brief, _ = brief_script
    r = Capture()
    ex = ["An octopus has three hearts and blue blood.", "Your brain edits every memory you keep."]
    script = writer.build(ctx, {"brief": brief, "exemplars": ex, "hook_style": "question"}, router=r)
    hooks = next(p for b, s, p in r.prompts if s == "hooks")
    draft = next(p for b, s, p in r.prompts if s == "draft")
    for prompt in (hooks, draft):
        assert "worked well on this channel" in prompt and all(e in prompt for e in ex)
    assert "Style: question" in hooks
    assert script["beats"]  # the deterministic fallback still writes the script


def test_rule_hook_follows_the_chosen_style():
    hooks = ["Octopuses pump blood with three hearts.", "Why would one animal need three hearts?", "Once, a diver met one."]
    assert memory.pick_hook(hooks, "question") == hooks[1]
    assert memory.pick_hook(hooks, "number") == hooks[0]
    assert memory.pick_hook(hooks, "story") == hooks[2]
    assert memory.pick_hook(hooks, "surprise") == hooks[0]


def test_title_exemplars_appear_in_the_packaging_prompt(ctx, brief_script):  # noqa: F811
    brief, script = brief_script
    r = Capture()
    packaging.build(ctx, brief, script, router=r, style="number", exemplars=["3 hearts, 1 octopus"])
    p = next(p for b, s, p in r.prompts if s == "titles")
    assert "Style: number" in p and "3 hearts, 1 octopus" in p


def test_stats_collector_records_uploads_once_and_fills_views():
    entry = {"job_id": "j1", "director": "stickman", "topic": "Octopus", "youtube_video_id": "YT1", "voice": "en-US-GuyNeural",
             "script": "Why would one animal need three hearts? Here is why.", "meta": {"title": "Three hearts #Shorts"},
             "styles": {"hook": "question", "title": "number", "thumb_layout": "nonsense"}, "thumbnails": {"chosen": "b"}}
    r = memory.record_upload(entry, now=NOW)
    assert r["styles"] == {"hook": "question", "title": "number"} and r["title"] == "Three hearts" and r["thumbnail"] == "b"
    assert r["hook"] == "Why would one animal need three hearts"
    assert memory.record_upload(entry, now=NOW) is None and len(memory.load()) == 1
    assert memory.record_upload({"job_id": "x"}) is None
    items = [{"youtube_video_id": "YT1", "views": 120}]
    assert memory.update_views(items, now=NOW + datetime.timedelta(hours=10)) == 0
    assert memory.update_views(items, now=NOW + datetime.timedelta(hours=50)) == 1
    items[0]["views"] = 900
    assert memory.update_views(items, now=NOW + datetime.timedelta(days=8)) == 1
    stored = memory.load()[0]
    assert (stored["views_48h"], stored["views_7d"]) == (120, 900) and memory.reward(stored) == 900


def test_sync_views_feeds_memory(monkeypatch):
    from pipeline import upload
    from scripts import export_dashboard_data, sync_views
    memory.save([{"youtube_video_id": "YT9", "uploaded_at": "2026-01-01T00:00:00+00:00", "views_48h": None, "views_7d": None}])
    item = queue.add("t", "facts", "s", "v.mp4")
    queue.set_status(item["id"], "approved")
    queue.mark_uploaded(item["id"], "YT9")
    queue.update(item["id"], views=321)
    monkeypatch.setattr(upload, "sync_all_views", lambda: {"updated": 1, "results": []})
    monkeypatch.setattr(export_dashboard_data, "export_all", lambda: None)
    assert sync_views.main() == 0
    assert memory.load()[0]["views_7d"] == 321


def test_published_entries_carry_the_chosen_styles(made):  # noqa: F811
    from pipeline import director_remote as remote
    from scripts import director_make as dm
    dm.publish(made, "Majenayu/YASGU", create_releases=False)
    for e in remote.load_manifest()["entries"]:
        assert set(e["styles"]) == set(memory.ARMS) and all(e["styles"][d] in memory.ARMS[d] for d in memory.ARMS)
