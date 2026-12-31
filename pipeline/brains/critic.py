"""Critic brain (plan.md 6.8): stop weak or risky videos before they reach the owner, and say why.

All auditors run for each ready director; any failing finding blocks a `pass`:
- tech_inspector (deterministic): loudness window, blackdetect, freezedetect (ffmpeg), caption coverage (every spoken
  word inside a caption cue), no clip repeated inside one video.
- rights_auditor (deterministic): every credit has licence, title and https page URL (I3), the licence passes
  realistic.license_ok (the same allowlist the curator uses), no clip used more than 3 times in the last 14 days.
- fact_auditor (LLM judge, a different provider than the Writer when possible): every claim against its source quote.
- policy_auditor (word lists + packaging compliance; optional LLM check).
- human_feel_auditor (deterministic): script lint, voice QA and thumbnail legibility as a 0-100 score, weakest area named.
LLM auditors that cannot run (no provider) are recorded as skipped, never as passed silently.

Verdict per director (qa_report schema): pass | retry {brain, reason} | needs_attention. Only problems another run
can fix are retried: realistic footage visuals (new clip choice) and the thumbnail. The orchestrator re-runs exactly
that brain, at most limits.critic_reroutes_per_brain times; after that the verdict becomes needs_attention. A
needs_attention preview is still published so the owner can watch it; the findings show on its card.
"""
import json
import re
import subprocess

from pipeline import config
from pipeline.brains import schemas
from pipeline.brains.core import Agent, NeedsAttention, Slot, run_slot
from pipeline.brains.llm import ask

LOUDNESS = (-18.0, -10.0)
FREEZE_SECONDS = 2.5
MAX_CLIP_USES = 3
POLICY = [
    (re.compile(r"\b(kill yourself|hate (all|every)|subhuman|go back to your country)\b", re.I), "hate or harassment wording"),
    (re.compile(r"\b(child|kid|minor)s? (alone )?(in danger|playing with (fire|knives|guns))", re.I), "minors in danger"),
    (re.compile(r"\b(mickey mouse|spider-?man|pikachu|harry potter|elsa|batman|superman)\b", re.I), "copyrighted character name"),
]
REROUTABLE = {"visuals": ("realistic_footage",), "thumbnail": ("stickman", "realistic_footage")}


def _ffmpeg(args, timeout=300):
    p = subprocess.run([config.ffmpeg_bin(), "-hide_banner", "-nostats", *args], capture_output=True, text=True,
                       timeout=timeout, stdin=subprocess.DEVNULL)
    return p.stderr


def measure(video):
    """{"lufs": float|None, "black": [start...], "freeze": [start...]} from one ffmpeg pass per filter."""
    out = {"lufs": None, "black": [], "freeze": []}
    err = _ffmpeg(["-i", str(video), "-map", "0:a:0?", "-af", "ebur128", "-f", "null", "-"])
    m = re.findall(r"I:\s+(-?[\d.]+) LUFS", err)
    if m:
        out["lufs"] = float(m[-1])
    err = _ffmpeg(["-i", str(video), "-an", "-vf", f"blackdetect=d=0.5:pix_th=0.10,freezedetect=n=0.003:d={FREEZE_SECONDS}",
                   "-f", "null", "-"])
    out["black"] = [float(x) for x in re.findall(r"black_start:(-?[\d.]+)", err)]
    out["freeze"] = [float(x) for x in re.findall(r"freeze_start: (-?[\d.]+)", err)]
    return out


def caption_gaps(sb):
    cues = [(float(c["start"]), float(c["end"])) for c in sb.get("captions") or []]
    words = sb["narration"].get("words") or []
    return [w["word"] for w in words if not any(a - 0.05 <= (w["start"] + w["end"]) / 2 <= b + 0.05 for a, b in cues)]


def tech_inspector(director, render, sb, levels):
    findings, retry = [], False
    if levels.get("lufs") is None:
        findings.append("tech: no audio loudness could be measured")
    elif not LOUDNESS[0] <= levels["lufs"] <= LOUDNESS[1]:
        findings.append(f"tech: loudness {levels['lufs']} LUFS outside {LOUDNESS[0]} to {LOUDNESS[1]}")
    if levels.get("black"):
        findings.append(f"tech: black frames at {levels['black'][:3]} s")
        retry = True
    if levels.get("freeze"):
        findings.append(f"tech: picture frozen for {FREEZE_SECONDS}+ s at {levels['freeze'][:3]} s")
        retry = True
    missing = caption_gaps(sb)
    if missing:
        findings.append(f"tech: {len(missing)} spoken words have no caption (first: {missing[0]})")
    keys = [s.get("clip_key") or s.get("page_url") for s in render.get("sources") or [] if s.get("source") != "original_motion_graphic"]
    if len(keys) != len(set(keys)):
        findings.append("tech: the same clip is used twice in this video")
        retry = True
    return findings, retry


def rights_auditor(director, render, recent=None):
    findings = []
    if director != "realistic_footage":
        return findings
    from pipeline.directors import footage_providers, realistic
    recent = recent or footage_providers.recently_used
    srcs = render.get("sources") or []
    if not srcs:
        findings.append("rights: no clip sources recorded")
    for s in srcs:
        if s.get("source") == "original_motion_graphic":
            continue
        if not (s.get("license") and s.get("title") and str(s.get("page_url") or "").startswith("https://")):
            findings.append(f"rights: incomplete credit for {str(s.get('title') or s.get('page_url'))[:60]}")
        elif not realistic.license_ok(s["license"], s.get("creator"), s.get("license_url"), s.get("page_url")):
            findings.append(f"rights: licence {s['license']} is not in the allowlist")
        key = s.get("clip_key")
        if key and len(recent(key)) >= MAX_CLIP_USES:
            findings.append(f"rights: clip used {len(recent(key))} times in 14 days")
    return findings


def fact_agent(router, brief, script):
    def fn(ctx, data, feedback):
        quotes = "\n".join(f"[{i}] {f['quote']}" for i, f in enumerate(brief["facts"]))
        claims = "\n".join(f"- {c['text']} (fact {c['fact_index']})" for b in script["beats"] for c in b.get("claims", []))
        res = ask(router, "complete_judge", ctx, "critic", "fact_auditor", [
            {"role": "user", "content": f"Source quotes:\n{quotes}\nClaims:\n{claims}\nList every claim its quote does not support. "
             "JSON: {\"unsupported\": [claim text]}"}],
            validator=lambda o: None if isinstance(o.get("unsupported"), list) else "unsupported must be a list",
            avoid=router.winner(ctx, "writer", "draft") if router else None)
        return [f"facts: unsupported claim: {str(c)[:200]}" for c in res["unsupported"]]
    return Agent("fact_auditor", fn, provider="llm")


def policy_auditor(script, pack):
    text = " ".join(b["text"] for b in script["beats"]) + " " + (pack or {}).get("title", "") + " " + (pack or {}).get("description", "")
    findings = [f"policy: {why}" for rx, why in POLICY if rx.search(text)]
    if pack:
        from pipeline.brains import packaging
        findings += [f"policy: {p}" for p in packaging.compliance(pack, script, pack.get("language", "en"))]
    return findings


def human_feel(script, voice_art, thumbs):
    """0-100 per area, and the weakest area. Lint average sentence 6-16 words; voice QA; thumbnail legibility."""
    scores = {}
    avg = (script.get("lint") or {}).get("avg_sentence_words") or 0
    scores["script"] = 100 if 6 <= avg <= 16 else max(0, 100 - 10 * min(abs(avg - 6), abs(avg - 16)))
    if (script.get("lint") or {}).get("banned_hits"):
        scores["script"] = min(scores["script"], 40)
    if voice_art:
        from pipeline.brains import voice
        problems = voice.voice_qa(voice_art.get("words") or [], {"true_peak_db": voice_art.get("true_peak_db", -2)},
                                  script.get("language", "en"))
        scores["voice"] = max(0, 100 - 25 * len(problems))
    if thumbs:
        chosen = next((v for v in thumbs["variants"] if v["id"] == thumbs["chosen"]), thumbs["variants"][0])
        scores["thumbnail"] = 100 if chosen["scores"]["legible_small"] else 30
    total = round(sum(scores.values()) / len(scores)) if scores else 0
    weakest = min(scores, key=scores.get) if scores else None
    return total, scores, weakest


def _load(path):
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    except ValueError:
        return None


def review(ctx, job, brief, script, router=None, measure_fn=None, recent=None, reroutes=None):
    """One qa_report per ready director. reroutes: {brain: count} already used (limits retries)."""
    from pipeline.brains import thumbnail
    reroutes = reroutes or {}
    measure_fn = measure_fn or measure
    limit = int(ctx.limits.get("critic_reroutes_per_brain", 2))
    sb = json.loads((ctx.job_dir / "storyboard.json").read_text(encoding="utf-8"))
    pack = _load(ctx.artifact_path("packaging"))
    voice_art = _load(ctx.artifact_path("voice"))
    facts = run_slot(ctx, "critic", Slot("fact_auditor", [fact_agent(router, brief, script)], required=False), script) if brief else None
    if facts is None:
        ctx.record(brain="critic", slot="fact_auditor", agent="fact_auditor", status="skipped", note="no LLM judge available")
    policy = policy_auditor(script, pack)
    out = {}
    for director, r in job["renders"].items():
        if r.get("status") != "preview_ready":
            continue
        tech, tech_retry = tech_inspector(director, r, sb, measure_fn(ctx.job_dir / r["video_path"]))
        rights = rights_auditor(director, r, recent)
        thumbs = thumbnail.for_render(ctx.job_dir, director, r["sha256"])
        feel, area_scores, weakest = human_feel(script, voice_art, thumbs)
        findings = tech + rights + (facts or []) + policy
        thumb_bad = thumbs is None or not area_scores.get("thumbnail", 100) >= 50
        if thumbs is None:
            findings.append("thumbnail: no thumbnail passed the judge")
        if feel < 40:
            findings.append(f"human feel: score {feel}, weakest area {weakest}")
        retry = None
        if tech_retry and not rights and not facts and not policy and director in REROUTABLE["visuals"] and reroutes.get("visuals", 0) < limit:
            retry = {"brain": "visuals", "reason": "; ".join(tech)[:300]}
        elif thumb_bad and len(findings) == 1 and reroutes.get("thumbnail", 0) < limit:
            retry = {"brain": "thumbnail", "reason": findings[0][:300]}
        verdict = "pass" if not findings else ("retry" if retry else "needs_attention")
        scores = {"human_feel": float(feel), **{k: float(v) for k, v in area_scores.items()}}
        report = {"verdict": verdict, "retry": retry, "scores": scores, "findings": [f[:300] for f in findings][:30]}
        problem = schemas.validate("qa_report", report)
        if problem:
            raise NeedsAttention(f"critic: {problem}", "critic", "verdict")
        out[director] = report
        ctx.record(brain="critic", slot="verdict", agent="critic", provider="local", status="ok", note=f"{director}: {verdict}")
    return out


def public(report):
    return {"verdict": report["verdict"], "scores": report["scores"], "findings": [f[:160] for f in report["findings"]][:8]}


def load(job_dir):
    p = job_dir / "brains" / "critic.json"
    return (_load(p) or {}).get("directors", {})


def for_render(job_dir, director, video_sha256):
    rep = load(job_dir).get(director)
    return rep if rep and rep.get("video_sha256") == video_sha256 else None


def after_render(ctx, job, brief=None, script=None, story=None, cfg=None, router=None, rerun=None, measure_fn=None, recent=None, **_):
    """Review, re-run one brain per retry verdict (rerun(brain, director, reason) -> new job), then store the result."""
    reroutes = {}
    while True:
        reports = review(ctx, job, brief, script, router=router, measure_fn=measure_fn, recent=recent, reroutes=reroutes)
        todo = [(d, r["retry"]) for d, r in reports.items() if r["verdict"] == "retry"]
        if not todo or rerun is None:
            break
        director, retry = todo[0]
        reroutes[retry["brain"]] = reroutes.get(retry["brain"], 0) + 1
        ctx.record(brain="critic", slot="reroute", agent="critic", provider="local", status="ok",
                   note=f"{retry['brain']} for {director}: {retry['reason']}")
        job = rerun(retry["brain"], director, retry["reason"]) or job
    for d, r in reports.items():
        if r["verdict"] == "retry":  # no rerun available: the owner decides
            r.update(verdict="needs_attention", retry=None)
        r["video_sha256"] = job["renders"][d]["sha256"]
        if r["verdict"] != "pass":
            ctx.flag(f"qa:{d}:{r['verdict']}")
    ctx.write_json(ctx.artifact_path("critic"), {"directors": reports, "reroutes": reroutes})
    return {"qa": {d: public(r) for d, r in reports.items()}, "job": job}
