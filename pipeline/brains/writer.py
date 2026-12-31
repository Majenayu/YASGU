"""Writer brain (plan.md 6.2): a short script for the ear, built only from the Brief's sourced facts. Output script.json.

Slots: hooks (optional) -> draft (llm_scriptwriter -> fact_scriptwriter) -> fact_check (claim_mapper, then an optional
LLM fact judge on a different provider) -> humanize (llm_humanizer -> rule_humanizer; lint must pass) -> fit.
Every spoken claim points at a brief fact (fact_index); source URLs are never written by an LLM.
"""
import re

from pipeline.brains import lint, schemas
from pipeline.brains.llm import ask
from pipeline.brains.core import Agent, AgentError, Brain, NeedsAttention, Slot, run_slot

ROLES = ("hook", "setup", "reveal", "payoff", "cta")
WPS = {"en": 2.6, "hi": 2.4}
CONTRACT = [(r"\bis not\b", "isn't"), (r"\bare not\b", "aren't"), (r"\bdo not\b", "don't"), (r"\bdoes not\b", "doesn't"),
            (r"\bit is\b", "it's"), (r"\bthat is\b", "that's"), (r"\bcannot\b", "can't"), (r"\byou are\b", "you're"),
            (r"\bthey are\b", "they're"), (r"\bthere is\b", "there's"), (r"\bwe are\b", "we're"), (r"\bwould not\b", "wouldn't")]
CTA = {"en": "Follow so you don't miss tomorrow's surprising fact.", "hi": "ऐसे ही रोचक तथ्यों के लिए फॉलो करें।"}
BRIDGE = {"en": ["Here's the twist.", "Now think about that.", "So what does that mean for you?"],
          "hi": ["अब असली बात सुनिए।", "सोचिए ज़रा।", "इसका मतलब क्या है?"]}


def _cap(s):
    s = s.strip()
    return s[:1].upper() + s[1:] if s else s


def split_long(sentence, max_words=16):
    """Split a long sentence at commas, semicolons or 'and'/'which' so each part is speakable."""
    words = sentence.split()
    if len(words) <= max_words:
        return [sentence]
    parts = re.split(r"(?<=[,;:])\s+|\s+(?=(?:and|which|while|but|because)\s)", sentence)
    out, cur = [], ""
    for p in parts:
        cand = (cur + " " + p).strip() if cur else p.strip()
        if cur and len(cand.split()) > max_words:
            out.append(cur)
            cur = p.strip()
        else:
            cur = cand
    if cur:
        out.append(cur)
    fixed = []
    for o in out:
        o = re.sub(r"[,;:]\s*$", "", o.strip())
        o = re.sub(r"^(and|which|while|but|because)\s+", "", o, flags=re.I)
        w = o.split()
        while len(w) > 22:
            fixed.append(_cap(" ".join(w[:14])) + ".")
            w = w[14:]
        if w:
            fixed.append(_cap(" ".join(w)).rstrip(".!?") + ".")
    return fixed


def speakable(text, lang="en"):
    t = lint.normalize_for_tts(re.sub(r"\s*\([^)]*\)", "", str(text)))
    t = re.sub(r"\s+([,.;:!?])", r"\1", t)
    if lang == "en":
        for pat, rep in CONTRACT:
            t = re.sub(pat, lambda m, rep=rep: rep[0].upper() + rep[1:] if m.group(0)[0].isupper() else rep, t, flags=re.I)
    return " ".join(t.split())


def fact_scriptwriter(brief, hook=None):
    """Deterministic draft: hook, then one beat per fact (max three), a bridge before the reveal, and a soft CTA."""
    lang = brief.get("language", "en")
    hook = hook or brief["hooks"][0]
    beats = [{"id": "b1", "role": "hook", "text": speakable(hook, lang), "claims": [], "emotion": "curious", "pace": "fast", "pause_after_ms": 400}]
    roles = ["setup", "reveal", "payoff"]
    for i, f in enumerate(brief["facts"][:3]):
        text = speakable(f["claim"], lang)
        if roles[i] == "reveal":
            text = BRIDGE[lang][0] + " " + text
        beats.append({"id": f"b{len(beats) + 1}", "role": roles[i], "text": text,
                      "claims": [{"text": speakable(f["claim"], lang)[:300], "fact_index": i}],
                      "emotion": ["calm", "surprised", "warm"][i], "pace": ["normal", "slow", "normal"][i], "pause_after_ms": [350, 700, 450][i]})
    beats.append({"id": f"b{len(beats) + 1}", "role": "cta", "text": CTA[lang], "claims": [], "emotion": "warm", "pace": "slow", "pause_after_ms": 300})
    return {"language": lang, "title_working": brief["topic"][:100], "beats": beats}


def claim_map_problems(script, brief):
    n = len(brief["facts"])
    problems = []
    for b in script["beats"]:
        for c in b.get("claims", []):
            if not isinstance(c.get("fact_index"), int) or not 0 <= c["fact_index"] < n:
                problems.append(f"beat {b['id']}: claim without a valid fact_index: {c.get('text', '')[:60]!r}")
        if b["role"] in ("setup", "reveal", "payoff") and not b.get("claims"):
            problems.append(f"beat {b['id']} ({b['role']}) makes no sourced claim")
    return problems


def rule_humanizer(script):
    """Make it sound spoken: you-address, contractions, short sentences, no digits; keeps claims and fact indexes."""
    lang = script["language"]
    out = []
    for b in script["beats"]:
        text = " ".join(" ".join(split_long(s, 22)) for s in re.split(r"(?<=[.!?])\s+", speakable(b["text"], lang)) if s)
        out.append({**b, "text": text})
    if lang == "en":
        full = " ".join(b["text"] for b in out)
        if len(re.findall(r"\byou(r|'re)?\b", full, re.I)) < 2:
            out[0]["text"] = out[0]["text"] + " You'll want to remember this."
        if not lint.CONTRACTIONS.search(" ".join(b["text"] for b in out)):
            out[-1]["text"] = "That's it. " + out[-1]["text"]
        if not any(len(lint.words(s)) <= 5 for b in out for s in lint.sentences(b["text"])):
            out[-1]["text"] = "Pretty wild, right? " + out[-1]["text"]
    return {**script, "beats": out}


def fit(script, target_seconds, wps):
    """Trim or flag so the spoken length matches the target (words / words-per-second)."""
    want = target_seconds * wps
    beats = list(script["beats"])
    total = lambda bs: sum(len(b["text"].split()) for b in bs)  # noqa: E731
    while total(beats) > want * 1.1 and len(beats) > 3:
        body = [i for i, b in enumerate(beats) if b["role"] == "payoff"] or [i for i, b in enumerate(beats) if b["role"] == "setup"]
        if not body:
            break
        beats.pop(body[-1])
    words = total(beats)
    return {**script, "beats": [{**b, "id": f"b{i + 1}"} for i, b in enumerate(beats)], "word_count": words,
            "est_seconds": round(words / wps, 1)}


def _examples(lines, what):
    """Few-shot block from the Memory brain's exemplar_picker (empty until the channel has rewarded videos)."""
    lines = [str(x)[:160] for x in lines or [] if x][:5]
    return (f"{what} that worked well on this channel (match their energy, do not copy them):\n" + "\n".join(f"- {x}" for x in lines) + "\n") if lines else ""


def llm_scriptwriter_agent(router, brief, hook, exemplars=None):
    def fn(ctx, data, feedback):
        facts = "\n".join(f"[{i}] {f['claim']}" for i, f in enumerate(brief["facts"]))
        res = ask(router, "complete", ctx, "writer", "draft", "creative", [
            {"role": "system", "content": "You write 30 second Short scripts that sound like a person telling a friend something fascinating. "
             "Use only the numbered facts. Spell numbers out. No symbols, no emoji. Answer in JSON."},
            {"role": "user", "content": f"Topic: {brief['topic']}\nAngle: {brief['angle']}\nOpening line: {hook}\nFacts:\n{facts}\n"
             + _examples(exemplars, "Opening lines") +
             "JSON: {\"title_working\": str, \"beats\": [{\"id\": \"b1\", \"role\": hook|setup|reveal|payoff|cta, \"text\": str, "
             "\"claims\": [{\"text\": str, \"fact_index\": int}], \"emotion\": curious|surprised|calm|warm|urgent, "
             "\"pace\": slow|normal|fast, \"pause_after_ms\": int}]}"}],
            validator=lambda o: None if isinstance(o.get("beats"), list) and o["beats"] else "beats missing")
        return {"language": brief["language"], "title_working": str(res.get("title_working") or brief["topic"])[:100], "beats": res["beats"]}
    return Agent("llm_scriptwriter", fn, provider="llm", llm=False)


def build(ctx, inputs, router=None):
    brief = inputs["brief"]
    lang = brief.get("language", "en")
    style, exemplars = inputs.get("hook_style"), inputs.get("exemplars") or []
    from pipeline.brains import memory
    hook = (run_slot(ctx, "writer", Slot("hooks", [_llm_hook_agent(router, brief, style, exemplars)], required=False), brief)
            or (memory.pick_hook(brief["hooks"], style) if style else brief["hooks"][0]))
    draft = run_slot(ctx, "writer", Slot("draft", [llm_scriptwriter_agent(router, brief, hook, exemplars),
                                                   Agent("fact_scriptwriter", lambda c, d, f: fact_scriptwriter(brief, hook), provider="local")],
                                         validator=lambda s: "; ".join(claim_map_problems(s, brief)) or None), brief)
    run_slot(ctx, "writer", Slot("fact_judge", [_fact_judge_agent(router, brief)], required=False), draft)
    human = rule_humanizer(draft)
    report = lint.lint_script(" ".join(b["text"] for b in human["beats"]), lang)
    if not report["ok"]:
        raise NeedsAttention(f"writer: script failed lint ({'; '.join(report['problems'])})", "writer", "humanize")
    ctx.record(brain="writer", slot="humanize", agent="rule_humanizer", provider="local", status="ok")
    wps = float((inputs.get("words_per_second") or WPS).get(lang, 2.6))
    out = fit(human, float(brief.get("target_seconds", 30)), wps)
    out["lint"] = {"avg_sentence_words": report["avg_sentence_words"], "banned_hits": report["banned_hits"]}
    problem = schemas.validate("script", out)
    if problem:
        raise NeedsAttention(f"writer: {problem}", "writer", "fit")
    return out


def _llm_hook_agent(router, brief, style=None, exemplars=None):
    def fn(ctx, data, feedback):
        res = ask(router, "complete", ctx, "writer", "hooks", "creative", [
            {"role": "user", "content": f"Write 6 opening lines (12 words or less, a concrete image or a question the viewer cares about, "
             f"never 'Did you know', never 'In today's video') for a Short about: {brief['topic']}. Angle: {brief['angle']}. "
             + (f"Style: {style}. " if style else "") + _examples(exemplars, "Opening lines") +
             "JSON: {\"hooks\": [str], \"best\": index}"}],
            validator=lambda o: None if isinstance(o.get("hooks"), list) and isinstance(o.get("best"), int) and 0 <= o["best"] < len(o["hooks"]) else "need hooks and best index")
        hook = str(res["hooks"][res["best"]])
        if len(hook.split()) > 12 or lint.lint_script(hook + " you you it's")["banned_hits"]:
            raise AgentError("invalid", "hook too long or uses a banned phrase")
        return hook
    return Agent("llm_hooksmith", fn, provider="llm")


def _fact_judge_agent(router, brief):
    def fn(ctx, script, feedback):
        facts = "\n".join(f"[{i}] {f['quote']}" for i, f in enumerate(brief["facts"]))
        claims = "\n".join(f"- {c['text']} (fact {c['fact_index']})" for b in script["beats"] for c in b.get("claims", []))
        res = ask(router, "complete_judge", ctx, "writer", "fact_judge", [
            {"role": "user", "content": f"Source quotes:\n{facts}\nClaims:\n{claims}\nIs every claim supported by its quote? "
             "JSON: {\"unsupported\": [claim text]}"}],
            validator=lambda o: None if isinstance(o.get("unsupported"), list) else "unsupported must be a list",
            avoid=router.winner(ctx, "writer", "draft") if router else None)
        if res["unsupported"]:
            raise NeedsAttention(f"writer: unsupported claims {res['unsupported'][:3]}", "writer", "fact_check")
        return True
    return Agent("llm_fact_judge", fn, provider="llm")


BRAIN = Brain("writer", lambda ctx, inputs: build(ctx, inputs), validate=lambda a: schemas.validate("script", a))
