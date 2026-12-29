"""Best ideas merged from Majen's other YouTube projects.
From D:\\Vectorflow\\Youtube (facts): weekly niche schedule, strict topic rules, used-topic dedupe, hook/fact/cta segments.
From D:\\Vectorflow\\youtube_automation (kids): transcript-based topic source, multi-provider image fallback chain, Made-for-Kids flag.
YASGU rule stays: realistic stock video first; these are helpers, not animation replacement.
"""
import json, pathlib, datetime
ROOT=pathlib.Path(__file__).resolve().parents[1]
USED=ROOT/"data"/"used_topics.json"
WEEKLY={0:"facts",1:"motivation",2:"facts",3:"money",4:"horror",5:"kids",6:"motivation"}
SEGMENTS={"hook":0.12,"body":0.73,"cta":0.15}
def niche_today(): return WEEKLY[datetime.date.today().weekday()]
def load_used():
    return json.loads(USED.read_text(encoding="utf-8")) if USED.exists() else []
def topic_used(topic):
    t=topic.strip().lower(); return any(t==u.strip().lower() for u in load_used())
def mark_used(topic):
    items=load_used()
    if not topic_used(topic): items.append(topic)
    USED.parent.mkdir(exist_ok=True); USED.write_text(json.dumps(items,indent=2),encoding="utf-8")
    return items
def script_rules(niche):
    return [
        "Hook in first 2 seconds, one strong line",
        "No repeated topic from used_topics.json",
        "Simple words, one idea per scene",
        "End with one soft CTA: follow for daily videos",
        "Kids niche only: mark Made for Kids on upload",
        f"Niche today: {niche}",
    ]
IMAGE_FALLBACK_CHAIN=["pollinations","huggingface","stability"]  # fallback only, stock video first
