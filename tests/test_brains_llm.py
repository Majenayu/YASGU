"""T-03 LLM router with faked HTTP: provider order, 429 cooldown, JSON repair, request shapes, health. No network."""
import json

import pytest

from pipeline.brains import config as bcfg, llm, state
from pipeline.brains.core import JobContext, NeedsAttention

KEYS = {"GROQ_API_KEY": "gk-SECRET-1", "GEMINI_API_KEY": "ge-SECRET-2", "OPENROUTER_API_KEY": "or-SECRET-3", "CF_ACCOUNT_ID": "acc", "CF_API_TOKEN": "cf-SECRET-4"}
MODELS = {p: {"creative": f"{p}-c", "strict_json": f"{p}-s", "judge": f"{p}-j"} for p in llm.PROVIDERS}


class FakeHTTP:
    def __init__(self, plan):
        self.plan, self.calls = plan, []  # plan: {provider: [(status, body_or_text, headers), ...]}

    def provider_of(self, url):
        return next(p for p in ("groq", "openrouter", "cloudflare", "generativelanguage") if p in url).replace("generativelanguage", "gemini")

    def post(self, url, headers, body, timeout=None):
        p = self.provider_of(url)
        self.calls.append((p, url, headers, body))
        seq = self.plan.get(p) or [(500, "no plan", {})]
        status, payload, hdrs = seq.pop(0) if len(seq) > 1 else seq[0]
        return status, hdrs, payload if isinstance(payload, str) else json.dumps(payload)

    def get(self, url, headers, timeout=None):
        p = self.provider_of(url)
        data = {"groq": {"data": [{"id": "groq-c"}]}, "openrouter": {"data": [{"id": "openrouter-c"}]},
                "gemini": {"models": [{"name": "models/gemini-c"}]}, "cloudflare": {"result": [{"name": "cloudflare-c"}]}}[p]
        return 200, {}, json.dumps(data)


def oa(content):
    return {"choices": [{"message": {"content": content}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}}


def gem(content):
    return {"candidates": [{"content": {"parts": [{"text": content}]}}], "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 3}}


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "FILE", tmp_path / "provider_state.json")


@pytest.fixture
def ctx(tmp_path):
    return JobContext("j", tmp_path / "job", sleep=lambda s: None)


def router(plan, keys=KEYS, models=MODELS, order=None):
    http = FakeHTTP(plan)
    cfg = bcfg.check({"slots": {"w.d": {"agents": ["x"]}}, "models": models, "llm": {"order": order or list(llm.DEFAULT_ORDER)}})
    r = llm.LLMRouter(cfg, env=lambda k: keys.get(k, ""), post=http.post, get=http.get)
    return r, http


def test_first_provider_answers_and_request_shape_is_openai_json_mode(ctx):
    r, http = router({"groq": [(200, oa('{"topic": "x"}'), {})]})
    out = r.complete(ctx, "strategist", "select", "strict_json", [{"role": "user", "content": "hi"}], validator=lambda o: None)
    assert out == {"topic": "x"}
    p, url, headers, body = http.calls[0]
    assert url == "https://api.groq.com/openai/v1/chat/completions" and headers["Authorization"] == "Bearer gk-SECRET-1"
    assert body["model"] == "groq-s" and body["temperature"] == 0.2 and body["response_format"] == {"type": "json_object"}
    t = ctx.trace[-1]
    assert t["provider"] == "groq" and t["model"] == "groq-s" and t["tokens_in"] == 10


def test_429_sets_cooldown_and_falls_to_the_next_provider(ctx):
    r, http = router({"groq": [(429, "slow down", {"retry-after": "120"})], "gemini": [(200, gem('{"ok": 1}'), {})]})
    assert r.complete(ctx, "w", "d", "creative", [{"role": "system", "content": "be brief"}, {"role": "user", "content": "q"}],
                      validator=lambda o: None) == {"ok": 1}
    assert not state.available("groq") and state.cooldown_left("groq") > 100
    p, url, headers, body = http.calls[1]
    assert url == "https://generativelanguage.googleapis.com/v1beta/models/gemini-c:generateContent"
    assert headers["x-goog-api-key"] == "ge-SECRET-2" and body["generationConfig"]["responseMimeType"] == "application/json"
    assert body["systemInstruction"] == {"parts": [{"text": "be brief"}]} and body["contents"] == [{"role": "user", "parts": [{"text": "q"}]}]
    # the cooled-down provider is skipped without a request on the next call
    r.complete(ctx, "w", "d", "creative", [{"role": "user", "content": "q"}], validator=lambda o: None)
    assert [c[0] for c in http.calls] == ["groq", "gemini", "gemini"]


def test_invalid_json_is_repaired_with_feedback_then_next_provider(ctx):
    r, http = router({"groq": [(200, oa("not json"), {}), (200, oa('{"n": 1}'), {})]})
    assert r.complete(ctx, "w", "d", "strict_json", [{"role": "user", "content": "q"}], validator=lambda o: None) == {"n": 1}
    assert "rejected" in http.calls[1][3]["messages"][-1]["content"]
    r, http = router({"groq": [(200, oa("nope"), {})], "gemini": [(200, gem('{"n": 2}'), {})]})
    assert r.complete(ctx, "w", "d", "strict_json", [{"role": "user", "content": "q"}], validator=lambda o: None) == {"n": 2}


def test_schema_failure_is_repaired_with_the_schema_message(ctx):
    good = {"verdict": "pass", "retry": None, "scores": {}, "findings": []}
    r, http = router({"groq": [(200, oa('{"verdict": "maybe"}'), {}), (200, oa(json.dumps(good)), {})]})
    assert r.complete(ctx, "critic", "judge", "judge", [{"role": "user", "content": "q"}], schema="qa_report") == good
    assert "qa_report" in http.calls[1][3]["messages"][-1]["content"]


def test_order_comes_from_brains_json(ctx):
    r, http = router({"cloudflare": [(200, {"success": True, "result": {"response": '{"a": 1}'}}, {})]},
                     order=["cloudflare", "groq"])
    assert r.complete(ctx, "w", "d", "judge", [{"role": "user", "content": "q"}], validator=lambda o: None) == {"a": 1}
    p, url, headers, body = http.calls[0]
    assert url == "https://api.cloudflare.com/client/v4/accounts/acc/ai/run/cloudflare-j" and headers["Authorization"] == "Bearer cf-SECRET-4"


def test_cloudflare_choices_shape_and_openrouter_headers(ctx):
    r, http = router({"cloudflare": [(200, {"success": True, "result": {"choices": [{"message": {"content": '{"b": 2}'}}]}}, {})]},
                     order=["cloudflare"])
    assert r.complete(ctx, "w", "d", "judge", [{"role": "user", "content": "q"}], validator=lambda o: None) == {"b": 2}
    r, http = router({"openrouter": [(200, oa("plain text"), {})]}, order=["openrouter"])
    assert r.complete(ctx, "w", "d", "creative", [{"role": "user", "content": "q"}]) == "plain text"
    assert http.calls[0][2]["X-OpenRouter-App-Visibility"] == "hidden" and "response_format" not in http.calls[0][3]


def test_missing_keys_or_models_are_skipped_not_errors(ctx):
    r, http = router({"gemini": [(200, gem('{"c": 3}'), {})]}, keys={"GEMINI_API_KEY": "ge-SECRET-2"})
    assert r.complete(ctx, "w", "d", "creative", [{"role": "user", "content": "q"}], validator=lambda o: None) == {"c": 3}
    assert [t["status"] for t in ctx.trace][:1] == ["skipped"] and not any(c[0] == "groq" for c in http.calls)
    r, http = router({}, models={})
    with pytest.raises(NeedsAttention, match="no model configured"):
        r.complete(ctx, "w", "d", "creative", [{"role": "user", "content": "q"}], validator=lambda o: None)
    assert not http.calls


def test_5xx_retries_then_moves_on_and_401_is_unavailable(ctx):
    r, http = router({"groq": [(503, "x", {}), (503, "x", {}), (503, "x", {})], "gemini": [(401, "bad key", {})],
                      "openrouter": [(200, oa('{"d": 4}'), {})]})
    assert r.complete(ctx, "w", "d", "creative", [{"role": "user", "content": "q"}], validator=lambda o: None) == {"d": 4}
    assert [c[0] for c in http.calls] == ["groq", "groq", "groq", "gemini", "openrouter"]


def test_judge_avoids_the_writer_provider_when_possible(ctx):
    r, http = router({"groq": [(200, oa('{"w": 1}'), {})], "gemini": [(200, gem('{"j": 1}'), {})]})
    r.complete(ctx, "writer", "draft", "creative", [{"role": "user", "content": "q"}], validator=lambda o: None)
    writer = r.winner(ctx, "writer", "draft")
    assert writer == "groq"
    assert r.complete_judge(ctx, "critic", "facts", [{"role": "user", "content": "q"}], validator=lambda o: None, avoid=writer) == {"j": 1}
    assert http.calls[-1][0] == "gemini"
    r2, _ = router({"groq": [(200, oa('{"j": 2}'), {})]}, keys={"GROQ_API_KEY": "gk-SECRET-1"})
    assert r2.complete_judge(ctx, "critic", "facts", [{"role": "user", "content": "q"}], validator=lambda o: None, avoid="groq") == {"j": 2}
    assert "same_provider_judge:critic.facts" in ctx.flags


def test_llm_call_budget_applies(ctx):
    ctx.limits["llm_calls_per_job"] = 1
    r, http = router({"groq": [(200, oa("bad"), {})], "gemini": [(200, gem('{"x": 1}'), {})]})
    with pytest.raises(NeedsAttention):
        r.complete(ctx, "w", "d", "strict_json", [{"role": "user", "content": "q"}], validator=lambda o: None)
    assert len(http.calls) == 1


def test_parse_json_handles_fences_and_prose():
    assert llm.parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert llm.parse_json('Sure! {"a": {"b": 2}} hope it helps') == {"a": {"b": 2}}


def test_health_lists_models_by_name_and_never_returns_keys():
    r, _ = router({})
    h = r.health()
    assert h["groq"]["models"] == ["groq-c"] and h["gemini"]["models"] == ["gemini-c"] and h["cloudflare"]["models"] == ["cloudflare-c"]
    assert "SECRET" not in json.dumps(h)
    r, _ = router({}, keys={})
    assert all(p["key"] is False for p in r.health().values())


def test_healthcheck_reports_disappeared_models(monkeypatch):
    from scripts import healthcheck
    r, _ = router({})
    cfg = bcfg.check({"slots": {"w.d": {"agents": ["x"]}}, "models": {"groq": {"creative": "gone-model"}}})
    report, _ = healthcheck.run(router=r, env=lambda k: KEYS.get(k, ""), edge=lambda: {"ok": True}, commons=lambda: {"ok": True}, cfg=cfg)
    assert report["missing_models"] == ["groq.creative=gone-model"] and report["ok"] is False
    assert report["secrets"]["GROQ_API_KEY"] is True and "SECRET" not in json.dumps(report)


def test_repo_brains_json_has_no_hard_coded_models_and_valid_sections():
    cfg = bcfg.load()
    assert cfg["llm"]["order"] == list(llm.DEFAULT_ORDER) and cfg["director"]["languages"] == ["en"]
    src = (bcfg.config.ROOT / "pipeline" / "brains" / "llm.py").read_text(encoding="utf-8")
    assert "llama" not in src.lower() and "gemini-2" not in src.lower() and ":free\"" not in src
