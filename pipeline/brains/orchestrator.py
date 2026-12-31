"""Run the brains in order and build a director job (plan.md 4, 8). Used by scripts/director_make.py.

Strategist -> Writer -> Planner -> [Voice] -> Visuals (previews.create_job_from_story) -> [Thumbnail, Packaging, Critic].
Optional stages are looked up by name, so later brains plug in without changing this file's contract.
Each brain writes output/previews/<job>/brains/<brain>.json; a re-run with the same JOB_ID resumes.
"""
import importlib

from pipeline import budget, previews
from pipeline.brains import config as bcfg
from pipeline.brains.core import Brain, JobContext, NeedsAttention, run_brain

LATER = ("voice", "thumbnail", "packaging", "critic")


def _optional(name):
    try:
        return importlib.import_module(f"pipeline.brains.{name}")
    except ImportError:
        return None


def public_brief(brief):
    """Manifest-safe summary of the Brief: topic, angle and source links only."""
    return {"topic": brief["topic"], "angle": brief["angle"],
            "sources": sorted({f["source_url"] for f in brief["facts"]})[:6],
            "realistic_feasible": brief["visual_plan"]["realistic_feasible"]}


def make_job(inputs, router=None, cfg=None, getter=None, probe=None, used=None, tts=None, **kw):
    """inputs from director_make.read_inputs. Returns {"job", "extras"}; raises NeedsAttention with a reason."""
    from pipeline.brains import planner, strategist, writer
    budget.ensure_can_run()
    cfg = cfg or bcfg.load()
    if router is None:
        try:
            from pipeline.brains.llm import LLMRouter
            router = LLMRouter(cfg)
        except Exception:  # noqa: BLE001 - no router means deterministic agents only
            router = None
    job_dir = previews.job_dir(inputs["job_id"])
    ctx = JobContext(inputs["job_id"], job_dir, limits=cfg.get("limits"))
    try:
        st_in = {"niche": inputs.get("niche") or (cfg.get("strategist", {}).get("niches") or ["facts"])[0],
                 "language": inputs.get("language") or "en", "topic": inputs.get("topic"),
                 "target_seconds": (cfg.get("director") or {}).get("default_seconds", 30),
                 "probe_threshold": (cfg.get("strategist") or {}).get("footage_probe_threshold", 6)}
        brief = run_brain(ctx, Brain("strategist", lambda c, i: strategist.build(c, i, agents={"router": router}, getter=getter,
                                                                                 probe=probe, used=used),
                                     strategist.BRAIN.validate), st_in)
        from pipeline.brains import memory
        records = memory.load()
        styles = memory.styles_for(ctx, records)
        writer_brief = brief
        if inputs.get("take") == "script" and len(brief["hooks"]) > 1:  # a new script take opens with another hook
            writer_brief = {**brief, "hooks": brief["hooks"][1:] + brief["hooks"][:1]}
        script = run_brain(ctx, Brain("writer", lambda c, i: writer.build(c, i, router=router), writer.BRAIN.validate),
                           {"brief": writer_brief, "words_per_second": (cfg.get("voice") or {}).get("words_per_second"),
                            "hook_style": styles["hook"], "exemplars": memory.exemplars("hook", records)})
        story = run_brain(ctx, Brain("planner", lambda c, i: planner.build(c, i, router=router), planner.BRAIN.validate),
                          {"brief": brief, "script": script})
        narration = None
        voice_mod = _optional("voice")
        if voice_mod is not None and hasattr(voice_mod, "narrate"):
            narration = voice_mod.narrate(ctx, story, script, cfg=cfg, tts=tts)
        directors = [d for d in inputs["directors"] if d != "realistic_footage" or brief["visual_plan"]["realistic_feasible"]]
        if not directors:
            directors = ["stickman"]
        if len(directors) < len(inputs["directors"]):
            ctx.flag("degraded:visuals.realistic_footage")
        extra = {"tts": tts} if tts and narration is None else {}
        job = previews.create_job_from_story(story, directors, narration=narration, job_id=inputs["job_id"], **extra, **kw)
        extras = {"mode": inputs.get("mode"), "parent_job_id": inputs.get("parent_job"), "brief": public_brief(brief), "styles": styles}
        common = {"brief": brief, "script": script, "story": story, "cfg": cfg, "router": router, "styles": styles,
                  "title_exemplars": memory.exemplars("title", records)}
        for name in ("thumbnail", "packaging"):
            mod = _optional(name)
            if mod is not None and hasattr(mod, "after_render"):
                extras.update(mod.after_render(ctx, job, **common) or {})
        critic = _optional("critic")
        if critic is not None and hasattr(critic, "after_render"):
            def rerun(brain_name, director, reason):
                """Critic reroute (plan.md 6.8): re-run exactly one brain for one director, with the reason noted."""
                nonlocal job
                if brain_name == "visuals":
                    job = previews.regenerate(job["job_id"], director, **{k: kw[k] for k in ("cache_dir", "search", "fetch") if k in kw})
                    ctx.record(brain="visuals", slot="reroute", agent=director, provider="local", status="ok", note=reason)
                thumb = _optional("thumbnail")
                if thumb is not None and brain_name in ("visuals", "thumbnail"):
                    extras.update(thumb.after_render(ctx, job, only=[director], feedback=reason, **common) or {})
                return job
            res = critic.after_render(ctx, job, rerun=rerun, **common) or {}
            job = res.pop("job", job)
            extras.update(res)
        extras["trace_summary"] = ctx.trace_summary()
        return {"job": job, "extras": extras}
    finally:
        try:
            job_dir.mkdir(parents=True, exist_ok=True)
            ctx.save_trace()
        except OSError:
            pass
