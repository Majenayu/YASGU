"""T-01 (plan.md 12): brains core. Slot fallback (retry, repair, next agent, degrade, stop), trace, resume, limits,
provider state, brains.json, schemas and lint. No network."""
import json
import re

import pytest

from pipeline.brains import config as bcfg, lint, schemas, state
from pipeline.brains.core import Agent, AgentError, Brain, JobContext, NeedsAttention, Slot, run_brain, run_slot


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


@pytest.fixture
def ctx(tmp_path):
    clock, slept = Clock(), []

    def sleep(s):
        slept.append(s)
        clock.t += s
    c = JobContext("job1", tmp_path / "job", clock=clock, sleep=sleep)
    c.slept, c.clock_obj = slept, clock
    return c


def agent(name, *results, provider=None, llm=False):
    """An agent that returns/raises the given results in order; records what feedback it got."""
    calls = []

    def fn(ctx, data, feedback):
        calls.append(feedback)
        r = results[min(len(calls) - 1, len(results) - 1)]
        if isinstance(r, Exception):
            raise r
        return r
    a = Agent(name, fn, provider=provider or name, llm=llm)
    a.calls = calls
    return a


def statuses(ctx):
    return [(t["agent"], t["status"]) for t in ctx.trace]


# ---------------- fallback levels ----------------

def test_first_agent_wins(ctx):
    a, b = agent("a", {"x": 1}), agent("b", {"x": 2})
    assert run_slot(ctx, "w", Slot("draft", [a, b]), {}) == {"x": 1}
    assert statuses(ctx) == [("a", "ok")] and not b.calls


def test_transient_errors_retry_with_backoff_then_succeed(ctx):
    a = agent("a", AgentError("transient", "429"), AgentError("transient", "503"), {"ok": True})
    assert run_slot(ctx, "w", Slot("draft", [a]), {}) == {"ok": True}
    assert ctx.slept == [2.0, 6.0] and statuses(ctx) == [("a", "transient"), ("a", "transient"), ("a", "ok")]


def test_retry_after_is_honoured(ctx):
    a = agent("a", AgentError("transient", "429", retry_after=11), {"ok": True})
    run_slot(ctx, "w", Slot("draft", [a]), {})
    assert ctx.slept == [11.0]


def test_transient_retries_are_bounded_then_next_agent(ctx):
    a = agent("a", AgentError("transient", "429"))
    b = agent("b", {"from": "b"})
    assert run_slot(ctx, "w", Slot("draft", [a, b]), {}) == {"from": "b"}
    assert len(a.calls) == 3 and ctx.slept == [2.0, 6.0]  # 1 try + 2 retries


def test_invalid_output_is_repaired_once_with_the_validator_message(ctx):
    a = agent("a", {"n": "bad"}, {"n": 3})
    slot = Slot("draft", [a], validator=lambda o: None if isinstance(o.get("n"), int) else "n must be an integer")
    assert run_slot(ctx, "w", slot, {}) == {"n": 3}
    assert a.calls == [None, "n must be an integer"] and ctx.trace[-1]["note"] == "repaired"


def test_still_invalid_after_repair_goes_to_next_agent(ctx):
    a = agent("a", {"n": "bad"})
    b = agent("b", {"n": 1})
    slot = Slot("draft", [a, b], validator=lambda o: None if isinstance(o.get("n"), int) else "n must be an integer")
    assert run_slot(ctx, "w", slot, {}) == {"n": 1}
    assert len(a.calls) == 2 and statuses(ctx) == [("a", "invalid"), ("a", "invalid"), ("b", "ok")]


def test_agent_reported_invalid_json_is_repaired(ctx):
    a = agent("a", AgentError("invalid", "not JSON"), {"ok": 1})
    assert run_slot(ctx, "w", Slot("draft", [a]), {}) == {"ok": 1} and a.calls == [None, "not JSON"]


def test_unavailable_is_skipped_without_retry(ctx):
    a = agent("a", AgentError("unavailable", "no key"))
    b = agent("b", "fine")
    assert run_slot(ctx, "w", Slot("draft", [a, b]), {}) == "fine"
    assert len(a.calls) == 1 and statuses(ctx)[0] == ("a", "skipped") and not ctx.slept


def test_fatal_and_crashing_agents_fall_through(ctx):
    a = agent("a", AgentError("fatal", "bad request"))
    b = agent("b", ZeroDivisionError("boom"))
    c = agent("c", "c wins")
    assert run_slot(ctx, "w", Slot("draft", [a, b, c]), {}) == "c wins"
    assert statuses(ctx) == [("a", "fatal"), ("b", "fatal"), ("c", "ok")]
    assert "ZeroDivisionError" in ctx.trace[1]["note"]


def test_optional_slot_degrades_and_records_flag(ctx):
    a = agent("a", AgentError("fatal", "x"))
    assert run_slot(ctx, "thumbnail", Slot("concept", [a], required=False), {}) is None
    assert ctx.flags == ["degraded:thumbnail.concept"]
    assert ctx.trace_summary()["degraded"] == ["degraded:thumbnail.concept"]


def test_required_slot_stops_with_reasons_never_silently(ctx):
    a = agent("a", AgentError("unavailable", "no key"))
    b = agent("b", AgentError("fatal", "model gone"))
    with pytest.raises(NeedsAttention) as err:
        run_slot(ctx, "voice", Slot("synthesis", [a, b]), {})
    assert err.value.brain == "voice" and err.value.slot == "synthesis"
    assert "a: unavailable: no key" in err.value.reason and "b: fatal: model gone" in err.value.reason


def test_collect_mode_runs_all_and_keeps_successes(ctx):
    a, b, c = agent("a", [1]), agent("b", AgentError("transient", "x")), agent("c", [3])
    out = run_slot(ctx, "strategist", Slot("candidates", [a, b, c], mode="collect"), {})
    assert out == [{"agent": "a", "output": [1]}, {"agent": "c", "output": [3]}]


def test_collect_mode_with_no_success_stops_when_required(ctx):
    with pytest.raises(NeedsAttention):
        run_slot(ctx, "strategist", Slot("candidates", [agent("a", AgentError("fatal", "x"))], mode="collect"), {})


# ---------------- limits ----------------

def test_llm_call_limit_makes_further_llm_agents_unavailable(ctx):
    ctx.limits["llm_calls_per_job"] = 2
    a = agent("a", AgentError("invalid", "bad"), llm=True)  # uses 2 calls (try + repair)
    b = agent("b", "never", llm=True)
    c = agent("c", "deterministic")
    assert run_slot(ctx, "w", Slot("draft", [a, b, c]), {}) == "deterministic"
    assert not b.calls and ("b", "skipped") in statuses(ctx) and ctx.llm_calls == 2


def test_job_time_limit_stops_the_job(ctx):
    ctx.limits["job_minutes"] = 1
    a = agent("a", AgentError("transient", "429", retry_after=59), AgentError("transient", "429", retry_after=59), "late")
    with pytest.raises(NeedsAttention, match="time limit"):
        run_slot(ctx, "w", Slot("draft", [a]), {})


# ---------------- trace and resume ----------------

def test_trace_is_saved_into_job_json_without_dropping_other_keys(ctx):
    ctx.job_dir.mkdir(parents=True)
    (ctx.job_dir / "job.json").write_text(json.dumps({"job_id": "job1", "renders": {"x": 1}}))
    run_slot(ctx, "w", Slot("draft", [agent("a", AgentError("unavailable", "no key")), agent("b", "ok")]), {})
    ctx.save_trace()
    job = json.loads((ctx.job_dir / "job.json").read_text())
    assert job["renders"] == {"x": 1} and len(job["trace"]) == 2
    keys = {"brain", "slot", "agent", "provider", "model", "status", "ms", "tokens_in", "tokens_out", "note"}
    assert all(set(t) == keys for t in job["trace"])
    assert job["trace_summary"] == {"agents": {"w.draft": ["b"]}, "degraded": []}
    assert "no key" not in json.dumps(job["trace_summary"])  # notes never reach the public summary


def test_resume_skips_a_finished_brain(ctx):
    built = []
    b = Brain("writer", lambda c, i: built.append(1) or {"v": 1}, validate=lambda a: None if a.get("v") == 1 else "bad")
    assert run_brain(ctx, b) == {"v": 1}
    assert run_brain(ctx, b) == {"v": 1}
    assert built == [1] and ctx.trace[-1]["agent"] == "resume"
    assert json.loads(ctx.artifact_path("writer").read_text()) == {"v": 1}


def test_resume_rebuilds_an_invalid_or_corrupt_artifact(ctx):
    b = Brain("writer", lambda c, i: {"v": 1}, validate=lambda a: None if a.get("v") == 1 else "bad")
    ctx.artifact_path("writer").parent.mkdir(parents=True)
    ctx.artifact_path("writer").write_text('{"v": 0}')
    assert run_brain(ctx, b) == {"v": 1}
    ctx.artifact_path("writer").write_text("{not json")
    assert run_brain(ctx, b) == {"v": 1}


def test_brain_output_that_fails_validation_is_not_saved(ctx):
    b = Brain("writer", lambda c, i: {"v": 0}, validate=lambda a: "v must be 1")
    with pytest.raises(NeedsAttention, match="v must be 1"):
        run_brain(ctx, b)
    assert not ctx.artifact_path("writer").exists()


def test_seeded_randomness_is_stable_per_job_brain_slot(tmp_path):
    a = JobContext("j", tmp_path).rng("voice", "plan").random()
    assert a == JobContext("j", tmp_path).rng("voice", "plan").random()
    assert a != JobContext("j", tmp_path).rng("voice", "other").random()


# ---------------- provider state ----------------

def test_provider_cooldown_after_429_and_daily_counter(tmp_path):
    p = tmp_path / "state.json"
    assert state.available("groq", path=p)
    state.record_request("groq", path=p)
    state.record_request("groq", path=p)
    assert state.load(p)["groq"]["requests_today"] == 2
    assert not state.available("groq", daily_limit=2, path=p)
    state.record_429("gemini", retry_after=30, now=1000.0, path=p)
    assert not state.available("gemini", now=1010.0, path=p) and state.available("gemini", now=1031.0, path=p)
    assert state.cooldown_left("gemini", now=1020.0, path=p) == pytest.approx(10.0)
    raw = p.read_text()
    assert "key" not in raw.lower() and not list(tmp_path.glob("*.tmp"))


def test_corrupt_provider_state_is_treated_as_empty(tmp_path):
    p = tmp_path / "state.json"
    p.write_text("{broken")
    assert state.available("groq", path=p) and state.record_request("groq", path=p)["requests_today"] == 1


# ---------------- brains.json ----------------

def test_repo_brains_json_is_valid():
    cfg = bcfg.load()
    assert cfg["limits"]["job_minutes"] == 45 and cfg["slots"]["strategist.candidates"]["mode"] == "collect"
    assert cfg["slots"]["voice.synthesis"]["agents"][0] == "edge_tts"
    assert cfg["slots"]["thumbnail.concept"]["required"] is False


@pytest.mark.parametrize("bad, msg", [
    ({"slots": {}}, "non-empty"),
    ({"slots": {"draft": {"agents": ["a"]}}}, "<brain>.<slot>"),
    ({"slots": {"w.d": {"agents": []}}}, "non-empty list"),
    ({"slots": {"w.d": {"agents": ["a", "a"]}}}, "twice"),
    ({"slots": {"w.d": {"agents": ["a"], "mode": "vote"}}}, "mode"),
    ({"slots": {"w.d": {"agents": ["a"]}}, "limits": {"job_minutes": 0}}, "positive"),
    ({"slots": {"w.d": {"agents": ["a"], "colour": 1}}}, "unknown key"),
])
def test_bad_brains_json_is_refused(bad, msg):
    with pytest.raises(bcfg.ConfigError, match=re.escape(msg)):
        bcfg.check(bad)


def test_slot_from_config_uses_configured_order_and_checks_agents(ctx):
    cfg = bcfg.check({"slots": {"w.draft": {"agents": ["second", "first"], "required": False}}})
    reg = {"first": agent("first", "1"), "second": agent("second", "2")}
    slot = bcfg.slot_from_config(cfg, "w.draft", reg)
    assert [a.name for a in slot.agents] == ["second", "first"] and slot.required is False
    assert run_slot(ctx, "w", slot) == "2"
    with pytest.raises(bcfg.ConfigError, match="not implemented"):
        bcfg.slot_from_config(cfg, "w.draft", {"first": reg["first"]})


def test_model_names_come_from_env_or_config_never_code():
    cfg = bcfg.check({"slots": {"w.d": {"agents": ["a"]}}, "models": {"groq": {"creative": "model-from-config"}}})
    assert bcfg.model_for(cfg, "groq", "creative", env=lambda k: "") == "model-from-config"
    assert bcfg.model_for(cfg, "groq", "creative", env=lambda k: "env-model" if k == "BRAINS_MODEL_GROQ_CREATIVE" else "") == "env-model"
    assert bcfg.model_for(cfg, "gemini", "judge", env=lambda k: "") is None


# ---------------- schemas ----------------

def good_brief():
    return {"brief_id": "b-20261231-01", "niche": "facts", "language": "en", "topic": "Why octopuses have three hearts",
            "angle": "Two hearts stop when it swims.", "why_now": "evergreen", "format": "explainer", "target_seconds": 30,
            "hooks": ["An octopus has three hearts."],
            "facts": [{"claim": "Octopuses have three hearts.", "source_url": "https://en.wikipedia.org/wiki/Octopus",
                       "source_title": "Octopus", "quote": "Octopuses have three hearts"}],
            "visual_plan": {"realistic_feasible": True, "probe_hits": 7, "stickman_ok": True}, "risk_flags": []}


def test_brief_schema_accepts_good_and_names_the_problem():
    assert schemas.validate("brief", good_brief()) is None
    b = good_brief(); b["facts"][0]["source_url"] = "http://insecure"
    assert "source_url" in schemas.validate("brief", b)
    b = good_brief(); b["extra"] = 1
    assert "unexpected key 'extra'" in schemas.validate("brief", b)
    b = good_brief(); b["target_seconds"] = True
    assert "number" in schemas.validate("brief", b)
    b = good_brief(); del b["facts"]
    assert "missing 'facts'" in schemas.validate("brief", b)


def test_script_and_qa_schemas():
    script = {"language": "en", "title_working": "Three hearts",
              "beats": [{"id": "b1", "role": "hook", "text": "An octopus has three hearts.", "claims": [{"text": "three hearts", "fact_index": 0}],
                         "emotion": "curious", "pace": "normal", "pause_after_ms": 350},
                        {"id": "b2", "role": "reveal", "text": "Two of them stop when it swims.", "claims": [],
                         "emotion": "surprised", "pace": "slow", "pause_after_ms": 600}],
              "word_count": 12, "est_seconds": 12, "lint": {"avg_sentence_words": 6.0, "banned_hits": []}}
    assert schemas.validate("script", script) is None
    script["beats"][0]["emotion"] = "angry"
    assert "emotion" in schemas.validate("script", script)
    qa = {"verdict": "retry", "retry": {"brain": "voice", "reason": "pause density too low"}, "scores": {"voice": 61}, "findings": []}
    assert schemas.validate("qa_report", qa) is None
    qa["retry"] = None
    assert schemas.validate("qa_report", qa) is None
    qa["scores"]["voice"] = 120
    assert "<= 100" in schemas.validate("qa_report", qa)
    v = schemas.validator("qa_report")
    assert v({"verdict": "pass", "retry": None, "scores": {}, "findings": []}) is None


def test_packaging_schema_has_the_metadata_keys_upload_uses():
    from pipeline import metadata
    meta = metadata.build_metadata("Three hearts", "facts", "An octopus has three hearts.", "en")
    pkg = {**meta, "title_candidates": [meta["title"]], "sources": [{"title": "Octopus", "url": "https://en.wikipedia.org/wiki/Octopus"}]}
    assert schemas.validate("packaging", pkg) is None


# ---------------- lint ----------------

@pytest.mark.parametrize("text, want", [
    ("73%", "seventy three percent"),
    ("$5", "five dollars"),
    ("It costs $1,250.", "It costs one thousand two hundred fifty dollars."),
    ("In 1969 & 2024", "In one thousand nine hundred sixty nine and two thousand twenty four"),
    ("3.14", "three point one four"),
    ("the 21st time", "the twenty first time"),
    ("a GIF (tiny)", "a jiff tiny"),
    ("well-known fact 😀", "well known fact"),
])
def test_normalize_for_tts(text, want):
    assert lint.normalize_for_tts(text, pronunciations={"GIF": "jiff"}) == want


def test_normalized_text_never_has_digits_or_symbols():
    out = lint.normalize_for_tts("Up 12% in 2024 (vs 7%) & $3.50/day #wow @you 1st 2nd 3rd 4th", pronunciations={})
    assert not re.search(r"[0-9%&$@#()/]", out)


def test_pronunciation_file_is_used():
    assert lint.normalize_for_tts("Look at this GIF, e.g. a cat.") == "Look at this jiff, for example a cat."


GOOD = ("You touch a hot pan and your hand jumps back. It's faster than a thought. "
        "Your spinal cord makes that call before your brain hears about it. "
        "Nerves in your skin send a signal that takes a shortcut. Pretty clever, right? "
        "The pain arrives a moment later, once the danger is already gone.")


def test_good_script_passes_lint():
    r = lint.lint_script(GOOD)
    assert r["ok"], r["problems"]
    assert 8 <= r["avg_sentence_words"] <= 14


@pytest.mark.parametrize("phrase", list(lint.BANNED))
def test_each_banned_phrase_is_rejected(phrase):
    r = lint.lint_script(GOOD + f" And {phrase} that is it for you.")
    assert phrase in r["banned_hits"] and not r["ok"]


@pytest.mark.parametrize("text, problem", [
    ("You are here. You are there. You are everywhere now, and you know it well.", "start with 'you'"),
    (GOOD + " " + " ".join(["word"] * 25) + ".", "longer than 22 words"),
    (GOOD.replace("It's", "It is").replace("right?", "is it not?"), "contractions"),
    ("The pan is hot and the hand jumps back fast. It is faster than any thought it seems. "
     "The cord decides before the brain hears about it at all. Short one here.", "'you'"),
    (GOOD + " It rose 50% today.", "digits or symbols"),
    ("A very long sentence that keeps going without ever stopping for breath here. Another long sentence keeps "
     "going without ever stopping for any breath. You know it and you're sure.", "no short sentence"),
])
def test_lint_problems(text, problem):
    r = lint.lint_script(text)
    assert not r["ok"] and any(problem in p for p in r["problems"]), r["problems"]


def test_hindi_skips_english_only_rules():
    r = lint.lint_script("यह एक छोटा वाक्य है जो आठ शब्दों से बना है। यह दूसरा वाक्य भी लगभग उतना ही लंबा है ना। बस इतना।", language="hi")
    assert not any("you" in p or "contraction" in p for p in r["problems"])
