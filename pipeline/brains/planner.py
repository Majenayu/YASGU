"""Planner brain (plan.md 6.3): script -> story dict accepted by previews.create_job_from_story (contract 2.1).

Slots: segmenter (deterministic) -> visual_director (llm_visual_director -> rule_director) -> cue_anchorer -> continuity.
"""
import re

from pipeline import config
from pipeline.brains.core import Agent, AgentError, Brain, NeedsAttention, Slot, run_slot
from pipeline.brains.llm import ask
from pipeline.directors.timeline import _norm

TEMPLATES = ("reaction", "explain_board", "object_zoom", "compare", "list_reveal", "timeline", "chart_bar", "story_scene", "cta_wave")
CUES = {"reaction": ("pop", "think", "wow"), "explain_board": ("title", "bullet1", "bullet2", "bullet3"),
        "object_zoom": ("object", "zoom", "label"), "compare": ("left", "right", "vs", "winner"),
        "list_reveal": ("item1", "item2", "item3", "item4"), "timeline": ("t1", "t2", "t3", "t4"),
        "chart_bar": ("bar1", "bar2", "bar3"), "story_scene": ("enter", "act", "react"), "cta_wave": ("wave", "name")}
ROLE_TEMPLATE = {"hook": "reaction", "setup": "explain_board", "reveal": "object_zoom", "payoff": "explain_board", "cta": "cta_wave"}
PROPS = ("laptop", "phone", "coin", "clock", "book", "plant")
PROP_WORDS = {"phone": "phone", "screen": "phone", "money": "coin", "coin": "coin", "dollar": "coin", "time": "clock", "clock": "clock",
              "hour": "clock", "year": "clock", "book": "book", "read": "book", "plant": "plant", "tree": "plant", "leaf": "plant",
              "computer": "laptop", "laptop": "laptop", "internet": "laptop"}
JOKERS = ("nature", "city", "sky", "water")
STOP = set("a an the of in on at to for and or but so is are was were be been it its it's this that these those you your you're "
           "we our they their them he she his her there here what why how when who which with from by as than then just only very "
           "can can't could would should will won't do does did don't doesn't not no yes about into over under up down out".split())
WPS = 2.6


def content_words(text):
    return [w for w in re.findall(r"[A-Za-z][A-Za-z'-]+", text) if w.casefold() not in STOP and len(w) > 2]


def sentences(text):
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]


def segment(script, wps=WPS, min_s=2.0, max_s=6.0):
    """Group sentences into 2-6 s segments, never splitting a sentence. Segment 1 is the hook."""
    segs, cur, cur_role = [], [], None

    def secs(parts):
        return sum(len(x.split()) for x in parts) / wps
    for beat in script["beats"]:
        for s in sentences(beat["text"]):
            if cur:
                hook_done = not segs and cur_role == "hook" and beat["role"] != "hook"
                role_change = beat["role"] != cur_role and secs(cur) >= min_s
                too_long = secs(cur) >= min_s and secs(cur + [s]) > max_s
                if hook_done or role_change or too_long:
                    segs.append({"role": cur_role, "text": " ".join(cur)})
                    cur = []
            if not cur:
                cur_role = beat["role"]
            cur.append(s)
    if cur:
        if segs and secs(cur) < min_s / 2:
            segs[-1]["text"] += " " + " ".join(cur)
        else:
            segs.append({"role": cur_role, "text": " ".join(cur)})
    return [dict(s, id=f"s{i + 1}") for i, s in enumerate(segs)]


def _anchor_words(text, n):
    words = content_words(text) or text.split()
    if len(words) <= n:
        return words + [words[-1]] * (n - len(words))
    step = (len(words) - 1) / max(1, n - 1)
    return [words[round(i * step)] for i in range(n)]


def rule_visual(seg, brief, topic):
    role = seg.get("role") or "setup"
    tmpl = ROLE_TEMPLATE.get(role, "explain_board")
    words = content_words(seg["text"])
    cue_ids = CUES[tmpl][: (3 if tmpl != "explain_board" else 3)]
    anchors = _anchor_words(seg["text"], len(cue_ids))
    prop = next((PROP_WORDS[w.casefold()] for w in words if w.casefold() in PROP_WORDS), "book")
    nouns = [w.casefold() for w in words][:3] or [topic]
    title = " ".join(content_words(topic)[:4]) or topic
    visual = {"title": title[:40], "bullets": [" ".join(words[i:i + 3]) for i in range(0, min(9, len(words)), 3)][:3],
              "prop": prop, "label": " ".join(words[:2])[:24] or title[:24]}
    queries = [" ".join(nouns[:2]), nouns[0], (content_words(topic)[0].casefold() if content_words(topic) else nouns[0])]
    q = list(dict.fromkeys(x for x in queries if x))[:3] + [JOKERS[sum(map(ord, seg["id"])) % len(JOKERS)]]
    return {"stickman": {"setting": "room", "template": tmpl, "cues": [{"id": c, "on": a} for c, a in zip(cue_ids, anchors)]},
            "footage": {"queries": q[:4], "keywords": list(dict.fromkeys(nouns))[:3] or [q[0]], "exclude": ["logo", "cartoon", "animation"]},
            "visual": visual}


def anchor_cues(seg_text, cues):
    """Every cue must be anchored to a word in its segment; replace unknown anchors with the nearest content word."""
    toks = [_norm(t) for t in seg_text.split()]
    content = [w for w in content_words(seg_text)] or seg_text.split()
    out = []
    for i, c in enumerate(cues):
        on = c.get("on", "")
        if _norm(on) not in toks:
            on = content[min(i, len(content) - 1)]
        if _norm(on) in toks:
            out.append({"id": str(c["id"]), "on": on})
    if not out and seg_text.split():
        out.append({"id": "pop", "on": seg_text.split()[0]})
    return out


def continuity(segs):
    """No template more than twice in a row (swap to explain_board/reaction); returns the fixed list."""
    run = 0
    for i, s in enumerate(segs):
        if i and s["stickman"]["template"] == segs[i - 1]["stickman"]["template"]:
            run += 1
        else:
            run = 0
        if run >= 2:
            alt = "reaction" if s["stickman"]["template"] != "reaction" else "explain_board"
            ids = CUES[alt][:len(s["stickman"]["cues"]) or 1]
            s["stickman"] = {**s["stickman"], "template": alt,
                             "cues": [{"id": cid, "on": c["on"]} for cid, c in zip(ids, s["stickman"]["cues"] or [{"on": s["text"].split()[0]}])]}
            run = 0
    return segs


def _voice_for(language):
    voices = config.load().get("voices", {})
    return voices.get(f"{language}_male") or next(iter(voices.values()))


def llm_visual_agent(router, brief, segs):
    def fn(ctx, data, feedback):
        lst = "\n".join(f"{s['id']} ({s['role']}): {s['text']}" for s in segs)
        res = ask(router, "complete", ctx, "planner", "visual_director", "strict_json", [
            {"role": "user", "content": f"Topic: {brief['topic']}. For each segment choose a stickman template from {list(TEMPLATES)}, "
             "2-4 cues whose 'on' word occurs in that segment, and stock footage queries (3, specific to generic), keywords (1-3), "
             f"exclude words.\n{lst}\nJSON: {{\"segments\": [{{\"id\", \"template\", \"cues\": [{{\"id\", \"on\"}}], \"queries\", \"keywords\", \"exclude\", \"label\"}}]}}"}],
            validator=lambda o: None if isinstance(o.get("segments"), list) and len(o["segments"]) == len(segs) else "need one entry per segment")
        out = []
        for s, v in zip(segs, res["segments"]):
            base = rule_visual(s, brief, brief["topic"])
            tmpl = v.get("template") if v.get("template") in TEMPLATES else base["stickman"]["template"]
            qs = [str(q)[:60] for q in (v.get("queries") or [])][:3] or base["footage"]["queries"]
            base["stickman"].update(template=tmpl, cues=v.get("cues") or base["stickman"]["cues"])
            base["footage"].update(queries=qs + [base["footage"]["queries"][-1]], keywords=[str(k)[:30] for k in (v.get("keywords") or [])][:3] or base["footage"]["keywords"],
                                   exclude=[str(k)[:30] for k in (v.get("exclude") or [])][:5] or base["footage"]["exclude"])
            if v.get("label"):
                base["visual"]["label"] = str(v["label"])[:24]
            out.append(base)
        return out
    return Agent("llm_visual_director", fn, provider="llm")


def build(ctx, inputs, router=None):
    brief, script = inputs["brief"], inputs["script"]
    segs = segment(script, float(inputs.get("words_per_second") or WPS))
    if not 2 <= len(segs) <= 12:
        raise NeedsAttention(f"planner: {len(segs)} segments (want 2 to 12)", "planner", "segmenter")
    ctx.record(brain="planner", slot="segmenter", agent="segmenter", provider="local", status="ok")
    visuals = run_slot(ctx, "planner", Slot("visual_director", [llm_visual_agent(router, brief, segs),
                                                                Agent("rule_director", lambda c, d, f: [rule_visual(s, brief, brief["topic"]) for s in segs], provider="local")]), segs)
    out = []
    for s, v in zip(segs, visuals):
        v["stickman"]["cues"] = anchor_cues(s["text"], v["stickman"]["cues"])
        if not any(q.strip() for q in v["footage"]["queries"]):
            raise NeedsAttention(f"planner: segment {s['id']} has no footage query", "planner", "visual_director")
        out.append({"id": s["id"], "text": s["text"], "role": s["role"], **v})
    out = continuity(out)
    counts = {}
    for s in out:
        counts[s["stickman"]["template"]] = counts.get(s["stickman"]["template"], 0) + 1
    slug = re.sub(r"[^a-z0-9]+", "-", brief["topic"].casefold()).strip("-")[:60] or "topic"
    total = sum(len(s["text"].split()) for s in out) / WPS
    story = {"slug": slug, "topic": brief["topic"], "voice": inputs.get("voice") or _voice_for(brief.get("language", "en")),
             "target_seconds": float(brief.get("target_seconds", 30)), "language": brief.get("language", "en"), "brief_id": brief["brief_id"],
             "storyboard_version": 2,
             "segments": [{"id": s["id"], "text": s["text"], "stickman": s["stickman"], "footage": s["footage"], "visual": s["visual"]} for s in out],
             "planner": {"template_counts": counts, "visual_changes_per_10s": round(sum(len(s["stickman"]["cues"]) for s in out) / max(total, 1) * 10, 1)}}
    return story


def validate_story(story):
    if not story.get("segments"):
        return "no segments"
    for s in story["segments"]:
        toks = [_norm(t) for t in s["text"].split()]
        for c in s["stickman"]["cues"]:
            if _norm(c["on"]) not in toks:
                return f"cue {c['id']} anchored to {c['on']!r} not in {s['id']}"
    return None


BRAIN = Brain("planner", lambda ctx, inputs: build(ctx, inputs), validate=validate_story)
