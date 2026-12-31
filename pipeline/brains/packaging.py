"""Packaging brain (plan.md 6.7): honest, searchable title, description and tags in the video's language.

packaging.json has the same keys as metadata.build_metadata (channel, title, description, hashtags, tags,
thumbnail_text, watermark, privacy, made_for_kids, category_id), so upload.py and public_manifest_check are unchanged,
plus title_candidates, sources and language. preview_publish._draft (and so director_publish.build_entries, which the
web publish path uses) reads it instead of calling build_metadata.

Slots: titles (llm_titlesmith -> llm_judge, fallback template_title), description (rule, from the script and the
brief's sources), tags (rule), compliance (rule word lists; the Critic turns any problem into needs_attention).
Disclosure: owner decision 7 (docs/owner-decisions.md): a plain description line, containsSyntheticMedia not set.
"""
import json
import pathlib
import re

from pipeline import metadata as metadata_mod
from pipeline.brains import schemas
from pipeline.brains.core import Agent, AgentError, Slot, run_slot
from pipeline.brains.llm import ask

DISCLOSURE = "Narration is computer-generated. Visuals are original animation or licensed footage."
META_KEYS = ("channel", "title", "description", "hashtags", "tags", "thumbnail_text", "watermark", "privacy",
             "made_for_kids", "category_id")
SHOUTING = re.compile(r"\b[A-Z]{4,}\b")
CLICKBAIT = re.compile(r"you won'?t believe|shocking|insane|mind[- ]?blowing|gone wrong|must watch|\!\!|\?\?", re.I)
ADVICE = [
    (re.compile(r"\b(cures?|cured|treats? (your|the) |heals? (your|the) |prevents? cancer|instead of (your )?(doctor|medicine))", re.I),
     "medical advice phrasing"),
    (re.compile(r"\b(you should (buy|sell|invest)|financial advice|investment advice|get rich|double your money|passive income)", re.I),
     "financial advice phrasing"),
    (re.compile(r"\b(guaranteed|100% (sure|proven|results)|risk[- ]free|works every time)", re.I), "claims of guaranteed results"),
]
STOP = set("the a an and or of to in on for with is are was were it its this that why how what who when where do does".split())


def _clean(t):
    t = re.sub(r"[^\w\s'’,:?!\-\u0900-\u097f]", " ", str(t or ""), flags=re.U)
    return " ".join(t.replace("_", " ").split()).strip(" -:")


def title_problems(title, max_chars=60, banned=()):
    t = str(title or "")
    if not 3 <= len(t) <= max_chars:
        return f"title must be 3-{max_chars} characters"
    if len(SHOUTING.findall(t)) >= 2 or (t.isupper() and len(t) > 8):
        return "no all-caps shouting"
    if CLICKBAIT.search(t):
        return "no clickbait phrasing"
    if any(b and b.casefold() == t.casefold() for b in banned):
        return "title repeats the thumbnail text"
    return None


def template_title(topic, max_chars=60):
    """Today's behaviour: the topic itself, cut at a word boundary."""
    t = _clean(topic) or "Daily Short"
    if len(t) > max_chars:
        t = t[:max_chars].rsplit(" ", 1)[0]
    return t


def with_suffix(title, suffix=True):
    return f"{title} #Shorts"[:100] if suffix else title[:100]


def _titlesmith(router, brief, script, max_chars, banned, style=None, exemplars=None):
    def fn(ctx, data, feedback):
        examples = [str(x)[:100] for x in exemplars or [] if x][:5]
        res = ask(router, "complete", ctx, "packaging", "titles", "creative", [
            {"role": "system", "content": f"You write YouTube Shorts titles: at most {max_chars} characters, concrete words first, a curiosity "
             "gap that the video answers, no false claims, no all-caps words, no emoji, no clickbait phrases. Answer in JSON."},
            {"role": "user", "content": f"Topic: {brief['topic']}\nAngle: {brief['angle']}\nScript: "
             f"{' '.join(b['text'] for b in script['beats'])[:1200]}\n" + (f"Style: {style}.\n" if style else "")
             + ("Titles that worked on this channel (do not copy):\n" + "\n".join(f"- {x}" for x in examples) + "\n" if examples else "")
             + (f"Fix this: {feedback}\n" if feedback else "") +
             "JSON: {\"titles\": [5 strings]}"}],
            validator=lambda o: None if isinstance(o.get("titles"), list) and o["titles"] else "titles missing")
        good = [_clean(t) for t in res["titles"] if not title_problems(_clean(t), max_chars, banned)]
        if not good:
            raise AgentError("invalid", "every title broke the rules (length, all caps, clickbait)")
        return list(dict.fromkeys(good))[:5]
    return Agent("llm_titlesmith", fn, provider="llm")


def _title_judge(router, brief, candidates):
    def fn(ctx, data, feedback):
        res = ask(router, "complete_judge", ctx, "packaging", "title_judge", [
            {"role": "user", "content": f"Video topic: {brief['topic']}. Which title is most honest and makes a viewer want to "
             "watch? Titles:\n" + "\n".join(f"[{i}] {t}" for i, t in enumerate(candidates)) + "\nJSON: {\"best\": index}"}],
            validator=lambda o: None if isinstance(o.get("best"), int) and 0 <= o["best"] < len(candidates) else "best index missing",
            avoid=router.winner(ctx, "packaging", "titles") if router else None)
        return candidates[res["best"]]
    return Agent("llm_judge", fn, provider="llm")


def sources(brief):
    seen, out = set(), []
    for f in brief.get("facts") or []:
        if f["source_url"] not in seen:
            seen.add(f["source_url"])
            out.append({"title": str(f.get("source_title") or f["source_url"])[:200], "url": f["source_url"]})
    return out[:10]


def describe(script, brief, hashtags):
    """Hook (lines 1-2, shown before "more"), a short summary, Sources, the disclosure line, then hashtags.
    Footage credits are appended later by metadata.with_credits, which keeps the total under the API limit."""
    beats = script["beats"]
    hook = [b["text"] for b in beats[:2]]
    summary = " ".join(b["text"] for b in beats[2:] if b["role"] in ("reveal", "payoff"))[:600]
    parts = ["\n".join(hook)]
    if summary:
        parts.append(summary)
    src = sources(brief)
    if src:
        parts.append("Sources:\n" + "\n".join(f"{s['title']} - {s['url']}" for s in src))
    parts.append(DISCLOSURE)
    parts.append(" ".join(hashtags))
    return "\n\n".join(parts)[:4000]


def make_tags(brief, niche):
    words = [w.lower() for w in re.findall(r"[\w\u0900-\u097f]+", brief["topic"], flags=re.U) if w.lower() not in STOP and len(w) > 2]
    from_sources = [_clean(s["title"]).lower()[:50] for s in sources(brief)][:2]
    tags = [brief["topic"].lower()[:50]] + words + from_sources + [niche, "shorts", metadata_mod.CHANNEL_NAME]
    out = []
    for t in tags:
        if t and t not in out:
            out.append(t[:50])
    return out[:10]


def compliance(pack, script, language="en"):
    """Rule checks. Returns a list of problems (empty when clean). The Critic blocks on any of them."""
    text = " ".join([pack["title"], pack["description"], " ".join(b["text"] for b in script["beats"])])
    problems = [why for rx, why in ADVICE if rx.search(text)]
    spoken = " ".join(b["text"] for b in script["beats"])
    deva = sum(1 for ch in spoken if "\u0900" <= ch <= "\u097f")
    letters = sum(1 for ch in spoken if ch.isalpha()) or 1
    if language == "en" and deva / letters > 0.1:
        problems.append("language mismatch: English video with Hindi text")
    if language == "hi" and deva / letters < 0.5:
        problems.append("language mismatch: Hindi video with mostly non-Hindi text")
    return problems


def build(ctx, brief, script, cfg=None, router=None, thumbnail_text=None, niche=None, style=None, exemplars=None):
    pcfg = (cfg or {}).get("packaging") or {}
    max_chars = int(pcfg.get("max_title_chars", 60))
    suffix = bool(pcfg.get("shorts_suffix", True))
    niche = niche or brief.get("niche") or "facts"
    language = script.get("language", "en")
    banned = [thumbnail_text] if thumbnail_text else []
    candidates = run_slot(ctx, "packaging", Slot("titles", [_titlesmith(router, brief, script, max_chars, banned, style, exemplars)], required=False), brief)
    template = template_title(brief["topic"], max_chars)
    candidates = list(dict.fromkeys((candidates or []) + [template]))
    chosen = template
    if len(candidates) > 1:
        chosen = run_slot(ctx, "packaging", Slot("title_judge", [_title_judge(router, brief, candidates)], required=False), brief) or candidates[0]
    else:
        ctx.record(brain="packaging", slot="titles", agent="template_title", provider="local", status="ok")
    hashtags = ["#Shorts", f"#{re.sub(r'[^a-z0-9]', '', niche.lower()) or 'facts'}", f"#{metadata_mod.CHANNEL_NAME}"]
    pack = {"channel": metadata_mod.CHANNEL_NAME, "title": with_suffix(chosen, suffix),
            "description": describe(script, brief, hashtags), "hashtags": hashtags, "tags": make_tags(brief, niche),
            "thumbnail_text": (thumbnail_text or brief["topic"].upper())[:40], "watermark": metadata_mod.WATERMARK_TEXT,
            "privacy": "public", "made_for_kids": False, "category_id": "22", "title_candidates": [c[:100] for c in candidates][:8],
            "sources": sources(brief), "language": language}
    ctx.record(brain="packaging", slot="description", agent="rule_description", provider="local", status="ok")
    ctx.record(brain="packaging", slot="tags", agent="rule_tags", provider="local", status="ok")
    problems = compliance(pack, script, language)
    ctx.record(brain="packaging", slot="compliance", agent="rule_compliance", provider="local", status="ok",
               note="; ".join(problems) or "clean")
    for p in problems:
        ctx.flag(f"compliance:{p}")
    problem = schemas.validate("packaging", pack)
    if problem:
        raise AgentError("invalid", problem)
    return pack


def load(job_dir):
    """packaging.json of a job, or None (old jobs: callers fall back to build_metadata)."""
    p = pathlib.Path(job_dir) / "brains" / "packaging.json"
    try:
        pack = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    except ValueError:
        return None
    return pack if pack and not schemas.validate("packaging", pack) else None


def meta(pack):
    return {k: pack[k] for k in META_KEYS}


def after_render(ctx, job, brief=None, script=None, story=None, cfg=None, router=None, styles=None, title_exemplars=None, **_):
    thumbs = {}
    try:
        from pipeline.brains import thumbnail
        thumbs = thumbnail.load(ctx.job_dir)
    except (ImportError, OSError):
        pass
    text = next((a["concept"]["overlay_text"] for a in thumbs.values()), None)
    pack = build(ctx, brief, script, cfg=cfg, router=router, thumbnail_text=text, style=(styles or {}).get("title"), exemplars=title_exemplars)
    ctx.write_json(ctx.artifact_path("packaging"), pack)
    return {"title": pack["title"]}
