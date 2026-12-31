"""Strategist brain (plan.md 6.1): pick a topic that is new, interesting, checkable and showable. Output brief.json.

Slots: candidates (collect) -> dedupe -> select -> fact_seed -> footage_probe (optional).
Topics are written to data/used_topics.json only when a job is published (mark_used), not when generated.
"""
import datetime
import json
import re

from pipeline import config, director_remote
from pipeline.brains import net, schemas
from pipeline.brains.llm import ask
from pipeline.brains.core import Agent, AgentError, Brain, NeedsAttention, Slot, run_slot
from pipeline.brains.lint import normalize_for_tts

BANK = config.ROOT / "data" / "topic_bank.json"
USED = config.ROOT / "data" / "used_topics.json"
STOP = set("a an the of in on at to for and or why how what is are was were do does did with by from your you we our it its this that".split())
# Feed entries about people, media or events are skipped: hard to illustrate legally and risky (plan 6.8 policy).
AVOID_DESC = re.compile(r"\b(born|film|series|album|song|singer|actor|actress|footballer|cricketer|politician|player|band|"
                        r"rapper|episode|season|video game|election|murder|killing|attack|war|died|death|president|minister)\b", re.I)


def norm_tokens(text):
    return {t for t in re.findall(r"[a-z0-9]+", str(text).casefold()) if t not in STOP}


def jaccard(a, b):
    a, b = norm_tokens(a), norm_tokens(b)
    return len(a & b) / len(a | b) if a and b else 0.0


def clean_title(t):
    return str(t or "").replace("_", " ").strip()


# ---------------- candidates ----------------

def wikipedia_feed_agent(getter=None, today=None):
    def fn(ctx, data, feedback):
        d = today or datetime.date.today()
        feed = net.wiki_feed(d - datetime.timedelta(days=1), getter=getter)
        arts = [feed.get("tfa")] + list((feed.get("mostread") or {}).get("articles") or [])
        out = []
        for a in arts:
            if not a or AVOID_DESC.search(str(a.get("description") or "")) or not a.get("title"):
                continue
            out.append({"topic": clean_title(a.get("title")), "wiki_title": clean_title(a.get("title")), "pageid": a.get("pageid"),
                        "source": "wikipedia_feed", "description": str(a.get("description") or "")[:120]})
        return out[:15]
    return Agent("wikipedia_feed", fn, provider="wikipedia")


def hackernews_agent(getter=None):
    def fn(ctx, data, feedback):
        return [{"topic": " ".join(i["title"].split())[:70], "wiki_title": None, "pageid": None, "source": "hackernews"}
                for i in net.hn_top(10, getter=getter)]
    return Agent("hackernews", fn, provider="hackernews")


def llm_brainstorm_agent(router):
    def fn(ctx, data, feedback):
        res = ask(router, "complete", ctx, "strategist", "brainstorm", "creative", [
            {"role": "system", "content": "You suggest topics for 30 second educational Shorts. Answer in JSON."},
            {"role": "user", "content": f"Give 15 ideas for the niche {data.get('niche', 'facts')!r}. Each idea must be checkable on "
             "English Wikipedia. JSON: {\"ideas\": [{\"topic\": str <= 70, \"angle\": one surprising sentence, \"wiki_title\": exact page title}]}"}],
            validator=lambda o: None if isinstance(o.get("ideas"), list) and o["ideas"] else "ideas must be a non-empty list")
        return [{"topic": str(i.get("topic", ""))[:70], "wiki_title": i.get("wiki_title"), "pageid": None, "source": "llm_brainstorm",
                 "angle": str(i.get("angle", ""))[:240]} for i in res["ideas"] if i.get("topic")]
    return Agent("llm_brainstorm", fn, provider="llm")


def own_analytics_agent(views_path=None):
    """Bias only: returns no candidates yet, but names the best niche (needs about 20 videos to mean anything)."""
    def fn(ctx, data, feedback):
        p = views_path or (config.ROOT / "data" / "views.json")
        try:
            views = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        except ValueError:
            views = {}
        if views:
            ctx.flag("best_niche:" + max(views, key=lambda n: (views[n] or {}).get("total_views", 0)))
        return []
    return Agent("own_analytics", fn, provider="local")


# ---------------- dedupe, select ----------------

def used_topics(manifest_path=None, used_path=None):
    used = []
    p = used_path or USED
    if p.exists():
        try:
            used = [str(x) for x in json.loads(p.read_text(encoding="utf-8"))]
        except ValueError:
            used = []
    used += [e.get("topic", "") for e in director_remote.load_manifest(manifest_path).get("entries", [])]
    return used


def dedupe(cands, used, used_pageids=(), threshold=0.6):
    seen, out = [], []
    for c in cands:
        if not c.get("topic") or any(jaccard(c["topic"], u) >= threshold for u in used + seen):
            continue
        if c.get("pageid") and c["pageid"] in used_pageids:
            continue
        seen.append(c["topic"])
        out.append(c)
    return out


CONTRAST = re.compile(r"\b(why|how|never|only|really|secret|actually|faster|slower|bigger|smaller|than|without)\b", re.I)


def rubric_score(c):
    s = 0
    if c.get("wiki_title"):
        s += 3
    if CONTRAST.search(c["topic"]):
        s += 2
    if re.search(r"\d|three|two|one|four|five|six|seven|eight|nine|ten", c["topic"], re.I):
        s += 1
    if c.get("source") == "wikipedia_feed":
        s += 1
    if 3 <= len(c["topic"].split()) <= 9:
        s += 1
    return s


def llm_editor_agent(router):
    def fn(ctx, cands, feedback):
        lst = "\n".join(f"{i}. {c['topic']}" for i, c in enumerate(cands))
        res = ask(router, "complete", ctx, "strategist", "select", "judge", [
            {"role": "system", "content": "You are a careful editor of short educational videos. Answer in JSON."},
            {"role": "user", "content": "Score each candidate 1-5 on curiosity, visual-ability, checkability, evergreen and risk (5 = low risk). "
             f"Pick the best.\n{lst}\nJSON: {{\"winner\": index, \"reason\": str}}"}],
            validator=lambda o: None if isinstance(o.get("winner"), int) and 0 <= o["winner"] < len(cands) else "winner must be a valid index")
        first = cands[res["winner"]]
        return [first] + [c for c in cands if c is not first]
    return Agent("llm_editor", fn, provider="llm")


def rubric_scorer_agent():
    def fn(ctx, cands, feedback):
        if not cands:
            raise AgentError("fatal", "no candidates")
        return sorted(cands, key=lambda c: -rubric_score(c))
    return Agent("rubric_scorer", fn, provider="local")


def topic_bank_agent(bank_path=None, used=None):
    def fn(ctx, cands, feedback):
        bank = json.loads((bank_path or BANK).read_text(encoding="utf-8"))["topics"]
        pool = [{"topic": b["topic"], "wiki_title": b["wiki"], "pageid": None, "source": "topic_bank"} for b in bank]
        pool = dedupe(pool, list(used or []))
        if not pool:
            raise AgentError("fatal", "topic bank exhausted")
        ctx.rng("strategist", "topic_bank").shuffle(pool)
        return pool
    return Agent("topic_bank", fn, provider="local")


# ---------------- facts ----------------

SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")
INTERESTING = re.compile(r"\d|\b(only|largest|smallest|most|first|fastest|longest|oldest|than|can|cannot|without|never|every|up to|about)\b", re.I)


def _speakable_len(s):
    return len(re.sub(r"\([^)]*\)", "", s).split())


def facts_from_summary(summary, intro=None, max_facts=6, lang="en"):
    """3-6 facts copied verbatim from the page text (quote is a substring of the fetched extract)."""
    extract = " ".join(str(intro or summary.get("extract") or "").split())
    url = ((summary.get("content_urls") or {}).get("desktop") or {}).get("page") or ""
    title = clean_title(summary.get("title"))
    if not url.startswith("https://") or not extract:
        return [], extract
    sentences = [s.strip() for s in SENT.split(extract)]
    ok = [s for s in sentences if 6 <= _speakable_len(s) <= 22 and len(s) <= 200 and '"' not in s
          and (lang != "en" or all(ord(ch) < 128 for ch in s))]
    if not ok:
        return [], extract
    first, rest = ok[0], ok[1:]
    rest = sorted(rest, key=lambda s: (-len(INTERESTING.findall(s)), ok.index(s)))[: max_facts - 1]
    chosen = [first] + sorted(rest, key=ok.index)
    facts = [{"claim": s[:300], "source_url": url[:500], "source_title": title[:200], "quote": s[:200]} for s in chosen]
    return facts, extract


def hooks_for(topic, facts):
    t = topic.strip().rstrip("?.")
    q = (f"Ever wondered {t[0].lower() + t[1:]}?" if t.lower().startswith(("why", "how", "what"))
         else f"Here's something surprising about {t[0].lower() + t[1:]}.")
    subject = clean_title(facts[0]["source_title"])
    return [q[:120], f"You won't look at {subject.lower()} the same way again."[:120],
            f"This is stranger than it sounds."[:120]]


def build(ctx, inputs, agents=None, getter=None, probe=None, used=None, today=None):
    """inputs: {niche, language, topic (optional)}; agents: override for tests."""
    inputs = inputs or {}
    lang = inputs.get("language") or "en"  # Hindi briefs come from hi.wikipedia.org (T-11)
    a = agents or {}
    data = {"niche": inputs.get("niche") or "facts"}
    used = list(used if used is not None else used_topics())
    if inputs.get("topic"):
        cands = [{"topic": inputs["topic"], "wiki_title": inputs.get("wiki_title") or inputs["topic"], "pageid": None, "source": "owner"}]
    else:
        got = run_slot(ctx, "strategist", Slot("candidates", a.get("candidates") or [wikipedia_feed_agent(getter, today), hackernews_agent(getter),
                       llm_brainstorm_agent(a.get("router")), own_analytics_agent()], mode="collect", required=False), data) or []
        cands = [c for g in got for c in g["output"]]
    cands = dedupe(cands, used)
    ranked = run_slot(ctx, "strategist", Slot("select", a.get("select") or [llm_editor_agent(a.get("router")), rubric_scorer_agent(),
                      topic_bank_agent(used=used)]), cands) if cands else None
    pool = list(ranked or []) + ([] if inputs.get("topic") else _bank_fallback(ctx, used))
    for c in pool[:8]:
        if not c.get("wiki_title"):
            continue
        try:
            summary = net.wiki_summary(c["wiki_title"], getter=getter, lang=lang)
        except AgentError as e:
            ctx.record(brain="strategist", slot="fact_seed", agent="wikipedia_summary", provider="wikipedia", status=e.kind, note=e.message)
            continue
        if c.get("pageid") is None:
            c["pageid"] = summary.get("pageid")
        try:
            intro = net.wiki_intro(c["wiki_title"], getter=getter, lang=lang)
        except AgentError:
            intro = None
        facts, extract = facts_from_summary(summary, intro, lang=inputs.get("language") or "en")
        if len(facts) < 3:
            ctx.record(brain="strategist", slot="fact_seed", agent="wikipedia_summary", provider="wikipedia", status="invalid",
                       note=f"only {len(facts)} usable facts for {c['wiki_title']}")
            continue
        ctx.record(brain="strategist", slot="fact_seed", agent="wikipedia_summary", provider="wikipedia", status="ok")
        topic = " ".join(normalize_for_tts(c["topic"], {}).split())[:70]
        hits = (probe or footage_probe)(c["wiki_title"])
        brief = {"brief_id": f"b-{(today or datetime.date.today()):%Y%m%d}-01", "niche": data["niche"], "language": inputs.get("language") or "en",
                 "topic": topic if len(topic) >= 3 else c["wiki_title"][:70],
                 "angle": (c.get("angle") or facts[0]["claim"])[:240], "why_now": "evergreen" if c["source"] == "topic_bank" else c["source"],
                 "format": "explainer", "target_seconds": float(inputs.get("target_seconds") or 30), "hooks": hooks_for(topic, facts),
                 "facts": facts, "visual_plan": {"realistic_feasible": hits >= int(inputs.get("probe_threshold", 6)), "probe_hits": int(hits),
                                                 "stickman_ok": True}, "risk_flags": []}
        problem = schemas.validate("brief", brief)
        if problem:
            ctx.record(brain="strategist", slot="fact_seed", agent="brief", status="invalid", note=problem)
            continue
        return brief
    raise NeedsAttention("strategist: no candidate had at least three sourced facts", "strategist", "fact_seed")


def _bank_fallback(ctx, used):
    try:
        return topic_bank_agent(used=used).fn(ctx, [], None)
    except AgentError:
        return []


def footage_probe(wiki_title, search=None, limit=10):
    """Count licensed Commons hits for the topic's main nouns (optional slot: errors mean 0 hits)."""
    from pipeline.directors import realistic
    search = search or (lambda q: realistic.search_commons(q, limit=limit, attempts=2))
    nouns = [w for w in re.findall(r"[A-Za-z]+", wiki_title) if w.casefold() not in STOP][:3] or [wiki_title]
    hits = 0
    for q in nouns:
        try:
            hits += sum(1 for c in search(q) if realistic.usable(c))
        except Exception:  # noqa: BLE001
            continue
    return hits


def mark_used(topic, used_path=None):
    p = used_path or USED
    items = []
    if p.exists():
        try:
            items = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            items = []
    if topic and not any(str(t).strip().casefold() == topic.strip().casefold() for t in items):
        items.append(topic)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(items, indent=2), encoding="utf-8")
    return items


BRAIN = Brain("strategist", lambda ctx, inputs: build(ctx, inputs), validate=lambda a: schemas.validate("brief", a))
