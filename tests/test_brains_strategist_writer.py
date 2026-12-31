"""T-05 Strategist and T-06 Writer (plan.md 6.1, 6.2) with offline fakes."""
import datetime
import json

import pytest

from pipeline.brains import lint, schemas, strategist, writer
from pipeline.brains.core import Agent, AgentError, JobContext, NeedsAttention

OCTO = ("An octopus is a soft-bodied, eight-limbed mollusc of the order Octopoda. The order consists of some 300 species "
        "and is grouped within the class Cephalopoda. An octopus can radically deform its shape, enabling it to squeeze through small gaps. "
        "Octopuses have three hearts and blue blood. They trail their appendages behind them as they swim backwards.")
TARDI = ("Tardigrades are a phylum of eight-legged segmented micro-animals. They can survive extreme temperatures and pressures. "
         "Tardigrades live in diverse regions of the biosphere, from mountaintops to the deep sea. There are about 1,500 known species in the phylum.")


def summary(title, extract):
    return {"title": title, "pageid": 22780, "extract": extract.split(". ")[0] + ".",
            "content_urls": {"desktop": {"page": f"https://en.wikipedia.org/wiki/{title}"}}}


def fake_getter(pages, feed=None, hn=None):
    def get(url, params=None):
        if "feed/featured" in url:
            return feed or {"tfa": None, "mostread": {"articles": []}}
        if "page/summary/" in url:
            t = url.rsplit("/", 1)[1]
            if t not in pages:
                raise AgentError("fatal", "HTTP 404")
            return summary(t, pages[t])
        if url.endswith("/w/api.php"):
            t = params["titles"].replace(" ", "_")
            return {"query": {"pages": [{"extract": pages.get(t, "")}]}}
        if "topstories" in url:
            return [1]
        if "/item/" in url:
            return hn or {"type": "story", "title": "Show HN: a tiny compiler"}
        raise AssertionError(url)
    return get


@pytest.fixture
def ctx(tmp_path):
    return JobContext("j", tmp_path / "job", sleep=lambda s: None)


TODAY = datetime.date(2026, 12, 31)


def test_owner_topic_gives_a_valid_sourced_brief(ctx):
    b = strategist.build(ctx, {"topic": "Why octopuses have three hearts", "wiki_title": "Octopus"},
                         getter=fake_getter({"Octopus": OCTO}), probe=lambda t: 8, used=[], today=TODAY)
    assert schemas.validate("brief", b) is None and b["brief_id"] == "b-20261231-01"
    assert 3 <= len(b["facts"]) <= 6 and all(f["quote"] in " ".join(OCTO.split()) for f in b["facts"])
    assert all(f["source_url"] == "https://en.wikipedia.org/wiki/Octopus" for f in b["facts"])
    assert b["visual_plan"] == {"realistic_feasible": True, "probe_hits": 8, "stickman_ok": True}
    assert b["hooks"][0] == "Ever wondered why octopuses have three hearts?"


def test_footage_probe_threshold_decides_realistic(ctx):
    b = strategist.build(ctx, {"topic": "Octopus hearts", "wiki_title": "Octopus"}, getter=fake_getter({"Octopus": OCTO}),
                         probe=lambda t: 2, used=[], today=TODAY)
    assert b["visual_plan"]["realistic_feasible"] is False


def test_feed_candidates_skip_people_and_media_and_duplicates(ctx):
    feed = {"tfa": {"title": "Some_Film", "description": "2026 film", "pageid": 1},
            "mostread": {"articles": [{"title": "Tardigrade", "description": "Phylum of micro-animals", "pageid": 2},
                                      {"title": "Octopus", "description": "Order of molluscs", "pageid": 3},
                                      {"title": "A_Singer", "description": "American singer (born 1990)", "pageid": 4}]}}
    b = strategist.build(ctx, {}, getter=fake_getter({"Tardigrade": TARDI, "Octopus": OCTO}, feed),
                         agents={"candidates": [strategist.wikipedia_feed_agent(fake_getter({}, feed), TODAY)]},
                         probe=lambda t: 0, used=["octopus facts that surprise"], today=TODAY)
    assert b["topic"] == "Tardigrade" and "Some Film" not in json.dumps(b)


def test_jaccard_dedupe_rejects_near_duplicates():
    used = ["Why octopuses have three hearts"]
    out = strategist.dedupe([{"topic": "Why do octopuses have three hearts?"}, {"topic": "How tardigrades survive"}], used)
    assert [c["topic"] for c in out] == ["How tardigrades survive"]
    assert strategist.dedupe([{"topic": "x y z", "pageid": 7}], [], used_pageids={7}) == []


def test_empty_candidates_fall_to_the_topic_bank(ctx, tmp_path):
    bank = tmp_path / "bank.json"
    bank.write_text(json.dumps({"topics": [{"topic": "How tardigrades survive almost anything", "wiki": "Tardigrade"}]}))
    nothing = Agent("wikipedia_feed", lambda c, d, f: [], provider="w")
    import pipeline.brains.strategist as s
    orig = s.BANK
    s.BANK = bank
    try:
        b = strategist.build(ctx, {}, agents={"candidates": [nothing]}, getter=fake_getter({"Tardigrade": TARDI}),
                             probe=lambda t: 0, used=[], today=TODAY)
    finally:
        s.BANK = orig
    assert b["why_now"] == "evergreen" and b["topic"].startswith("How tardigrades")


def test_llm_editor_invalid_json_repairs_then_falls_to_rubric(ctx):
    calls = []

    class Router:
        def complete(self, ctx, brain, slot, task, messages, schema=None, validator=None, exclude=()):
            calls.append(slot)
            raise NeedsAttention("all providers returned invalid JSON")
    cands = [{"topic": "Octopus", "wiki_title": "Octopus", "source": "x"}, {"topic": "Why tardigrades never die", "wiki_title": "Tardigrade", "source": "x"}]
    from pipeline.brains.core import Slot, run_slot
    ranked = run_slot(ctx, "strategist", Slot("select", [strategist.llm_editor_agent(Router()), strategist.rubric_scorer_agent()]), cands)
    assert ranked[0]["topic"] == "Why tardigrades never die" and calls == ["select"]
    assert [t["agent"] for t in ctx.trace][-1] == "rubric_scorer"


def test_quotes_are_substrings_and_too_few_facts_fails(ctx):
    with pytest.raises(NeedsAttention, match="three sourced facts"):
        strategist.build(ctx, {"topic": "Stub", "wiki_title": "Stub"}, getter=fake_getter({"Stub": "A stub. Too short."}),
                         probe=lambda t: 0, used=[], today=TODAY)


def test_mark_used_only_records_once(tmp_path):
    p = tmp_path / "used.json"
    strategist.mark_used("Octopus hearts", p)
    strategist.mark_used("octopus hearts", p)
    assert json.loads(p.read_text()) == ["Octopus hearts"]


# ---------------- writer ----------------

@pytest.fixture
def brief(ctx):
    return strategist.build(ctx, {"topic": "Why octopuses have three hearts", "wiki_title": "Octopus"},
                            getter=fake_getter({"Octopus": OCTO}), probe=lambda t: 8, used=[], today=TODAY)


def test_deterministic_writer_produces_a_lint_clean_sourced_script(ctx, brief):
    s = writer.build(ctx, {"brief": brief})
    assert schemas.validate("script", s) is None
    full = " ".join(b["text"] for b in s["beats"])
    assert lint.lint_script(full)["ok"] and not any(ch.isdigit() for ch in full)
    assert [b["role"] for b in s["beats"]][0] == "hook" and s["beats"][-1]["role"] == "cta"
    assert all(c["fact_index"] < len(brief["facts"]) for b in s["beats"] for c in b["claims"])
    assert s["est_seconds"] == round(s["word_count"] / 2.6, 1)
    assert "three hundred" in full  # digits spelled out


def test_unsupported_llm_claims_are_rejected_and_fall_back(ctx, brief):
    class Router:
        def complete(self, ctx, brain, slot, task, messages, schema=None, validator=None, exclude=()):
            if slot == "draft":
                out = {"title_working": "x", "beats": [{"id": "b1", "role": "hook", "text": "Hi you.", "claims": []},
                                                       {"id": "b2", "role": "reveal", "text": "Octopuses fly.", "claims": [{"text": "fly", "fact_index": 9}]}]}
                return out
            raise NeedsAttention("no")

        def winner(self, *a):
            return None

        def complete_judge(self, *a, **k):
            return {"unsupported": []}
    s = writer.build(ctx, {"brief": brief}, router=Router()) if False else None
    from pipeline.brains.core import Slot, run_slot
    draft = run_slot(ctx, "writer", Slot("draft", [writer.llm_scriptwriter_agent(Router(), brief, "hook"),
                                                    Agent("fact_scriptwriter", lambda c, d, f: writer.fact_scriptwriter(brief), provider="local")],
                                          validator=lambda x: "; ".join(writer.claim_map_problems(x, brief)) or None), brief)
    assert all(c["fact_index"] < len(brief["facts"]) for b in draft["beats"] for c in b["claims"])
    assert any(t["agent"] == "fact_scriptwriter" and t["status"] == "ok" for t in ctx.trace)


def test_fact_judge_flags_unsupported_claims(ctx, brief):
    class Router:
        def complete(self, *a, **k):
            raise NeedsAttention("no providers")

        def winner(self, *a):
            return "groq"

        def complete_judge(self, ctx, brain, slot, messages, schema=None, validator=None, avoid=None):
            assert avoid == "groq"
            return {"unsupported": ["Octopuses have three hearts"]}
    with pytest.raises(NeedsAttention, match="unsupported claims"):
        writer.build(ctx, {"brief": brief}, router=Router())


def test_fit_trims_long_scripts_to_target(brief):
    s = writer.fact_scriptwriter(brief)
    s["beats"].insert(3, dict(s["beats"][3], role="payoff", text=" ".join(["word"] * 60)))
    out = writer.fit(s, 30, 2.6)
    assert out["word_count"] <= 30 * 2.6 * 1.1 or len(out["beats"]) == 3
    assert [b["id"] for b in out["beats"]] == [f"b{i + 1}" for i in range(len(out["beats"]))]


def test_speakable_spells_out_and_contracts():
    assert writer.speakable("It is 73% (roughly) true , and it is not 5 m long.") == "It's seventy three percent true, and it isn't five m long."


def test_split_long_keeps_sentences_under_22_words():
    long = "The " + " ".join(f"word{i}" for i in range(40)) + ", and then more words follow here."
    parts = writer.split_long(long, 16)
    assert all(len(p.split()) <= 22 for p in parts)


def test_script_tokens_match_beat_text_contract(brief, ctx):
    """Every beat is spoken text only: the storyboard needs one voice word per whitespace token (plan 2.1)."""
    s = writer.build(ctx, {"brief": brief})
    for b in s["beats"]:
        assert not lint.SYMBOLS.search(b["text"])
