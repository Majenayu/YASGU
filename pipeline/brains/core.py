"""Shared runtime for brains: agents, slots, fallback, trace and resume (plan.md 4.1, 4.2, 5).

Fallback, in order, for each agent of a slot:
1. transient error (HTTP 429/5xx, timeout): retry the same agent, at most `retries` times, backoff 2 s then 6 s,
   honouring retry_after;
2. invalid output (agent said so, or the slot validator rejected it): ask the same agent once more with the error text
   as feedback ("repair"), then move on;
3. next agent in the slot (unavailable and fatal errors go straight here; unavailable is not an error, only noted);
4. when every agent failed: an optional slot is skipped and the job gets flag `degraded:<brain>.<slot>`; a required
   slot raises NeedsAttention with the reasons. Nothing fails silently: every attempt is in the trace.
"""
import datetime
import json
import os
import pathlib
import random
import time
import uuid

KINDS = ("transient", "invalid", "unavailable", "fatal")
BACKOFF = (2.0, 6.0)
MAX_BACKOFF = 60.0


class AgentError(Exception):
    """Raised by an agent. kind is one of KINDS."""

    def __init__(self, kind, message, retry_after=None):
        if kind not in KINDS:
            raise ValueError(f"Unknown AgentError kind {kind!r}")
        super().__init__(message)
        self.kind, self.message, self.retry_after = kind, str(message), retry_after


class NeedsAttention(RuntimeError):
    """A required slot (or a job limit) could not be satisfied. The reason is shown on the Pages card."""

    def __init__(self, reason, brain=None, slot=None):
        super().__init__(reason)
        self.reason, self.brain, self.slot = reason, brain, slot


class Agent:
    """One concrete implementation. fn(ctx, data, feedback) returns the output; feedback is the validator error text
    on a repair attempt, else None. llm=True counts the call against limits.llm_calls_per_job."""

    def __init__(self, name, fn, provider=None, model=None, llm=False):
        self.name, self.fn, self.provider, self.model, self.llm = name, fn, provider, model, llm

    def __repr__(self):
        return f"Agent({self.name!r})"


class Slot:
    def __init__(self, name, agents, required=True, mode="first_success", validator=None, retries=2):
        if mode not in ("first_success", "collect"):
            raise ValueError(f"Unknown slot mode {mode!r}")
        if not agents:
            raise ValueError(f"Slot {name!r} has no agents")
        self.name, self.agents, self.required, self.mode = name, list(agents), bool(required), mode
        self.validator, self.retries = validator, int(retries)


class JobContext:
    """Per-job state: folder, limits, trace, flags, seeded randomness. clock and sleep are injectable for tests."""

    def __init__(self, job_id, job_dir, limits=None, clock=time.monotonic, sleep=time.sleep, now=None):
        self.job_id, self.job_dir = str(job_id), pathlib.Path(job_dir)
        self.limits = {"job_minutes": 45, "llm_calls_per_job": 60, "critic_reroutes_per_brain": 2, **(limits or {})}
        self.clock, self.sleep = clock, sleep
        self.started = clock()
        self.trace, self.flags, self.llm_calls = [], [], 0
        self._now = now or (lambda: datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"))

    def rng(self, brain, slot):
        """Deterministic randomness per (job, brain, slot): re-runs make the same choices."""
        return random.Random(f"{self.job_id}:{brain}:{slot}")

    def check_deadline(self, brain=None, slot=None):
        limit = float(self.limits.get("job_minutes", 45)) * 60
        if self.clock() - self.started > limit:
            raise NeedsAttention(f"Job time limit of {self.limits['job_minutes']} minutes reached.", brain, slot)

    def flag(self, value):
        if value not in self.flags:
            self.flags.append(value)

    def record(self, **entry):
        base = {"brain": None, "slot": None, "agent": None, "provider": None, "model": None, "status": None,
                "ms": 0, "tokens_in": None, "tokens_out": None, "note": None}
        base.update({k: v for k, v in entry.items() if k in base})
        if base["note"]:
            base["note"] = " ".join(str(base["note"]).split())[:300]
        self.trace.append(base)
        return base

    def trace_summary(self):
        """Public-safe summary for the manifest: which agent produced each slot, and degraded flags. No notes."""
        winners = {}
        for t in self.trace:
            if t["status"] == "ok":
                winners.setdefault(f"{t['brain']}.{t['slot']}", []).append(t["agent"])
        return {"agents": winners, "degraded": [f for f in self.flags if f.startswith("degraded:")]}

    # ---------- persistence ----------
    def artifact_path(self, brain):
        return self.job_dir / "brains" / f"{brain}.json"

    def write_json(self, path, obj):
        path = pathlib.Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex[:6]}.tmp")
        tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)

    def save_trace(self):
        """Merge trace and flags into job.json (other keys of job.json are kept)."""
        p = self.job_dir / "job.json"
        job = {}
        if p.exists():
            try:
                job = json.loads(p.read_text(encoding="utf-8"))
            except ValueError:
                job = {}
        job["trace"], job["flags"] = list(self.trace), list(self.flags)
        job["trace_summary"] = self.trace_summary()
        self.write_json(p, job)


def _ms(ctx, t0):
    return int(round((ctx.clock() - t0) * 1000))


def _call(ctx, brain, slot, agent, data, feedback):
    if agent.llm:
        limit = int(ctx.limits.get("llm_calls_per_job", 60))
        if ctx.llm_calls >= limit:
            raise AgentError("unavailable", f"LLM call limit of {limit} per job reached")
        ctx.llm_calls += 1
    out = agent.fn(ctx, data, feedback)
    meta = {}
    if isinstance(out, tuple) and len(out) == 2 and isinstance(out[1], dict) and "_meta" in out[1]:
        out, meta = out[0], out[1]["_meta"]
    return out, meta


def _try_agent(ctx, brain, slot, agent, data):
    """Run one agent with retry (transient) and one repair (invalid). Returns (ok, output, last_note)."""
    feedback, repaired, retries, note = None, False, 0, None
    while True:
        ctx.check_deadline(brain, slot.name)
        t0 = ctx.clock()
        status, meta = None, {}
        try:
            out, meta = _call(ctx, brain, slot, agent, data, feedback)
            if slot.validator is not None:
                problem = slot.validator(out)
                if problem:
                    raise AgentError("invalid", problem)
            ctx.record(brain=brain, slot=slot.name, agent=agent.name, provider=agent.provider,
                       model=meta.get("model", agent.model), status="ok", ms=_ms(ctx, t0),
                       tokens_in=meta.get("tokens_in"), tokens_out=meta.get("tokens_out"),
                       note="repaired" if repaired else None)
            return True, out, None
        except AgentError as e:
            status, note = {"unavailable": "skipped"}.get(e.kind, e.kind), e.message
            ctx.record(brain=brain, slot=slot.name, agent=agent.name, provider=agent.provider,
                       model=meta.get("model", agent.model), status=status, ms=_ms(ctx, t0), note=e.message)
            if e.kind == "transient" and retries < slot.retries:
                delay = BACKOFF[min(retries, len(BACKOFF) - 1)]
                if e.retry_after is not None:
                    try:
                        delay = max(delay, float(e.retry_after))
                    except (TypeError, ValueError):
                        pass
                retries += 1
                ctx.sleep(min(MAX_BACKOFF, delay))
                continue
            if e.kind == "invalid" and not repaired:
                repaired, feedback = True, e.message
                continue
            return False, None, f"{agent.name}: {e.kind}: {e.message}"
        except NeedsAttention:
            raise
        except Exception as e:  # noqa: BLE001 - a crashing agent is a fatal error for that agent only
            note = f"{type(e).__name__}: {e}"
            ctx.record(brain=brain, slot=slot.name, agent=agent.name, provider=agent.provider, model=agent.model,
                       status="fatal", ms=_ms(ctx, t0), note=note)
            return False, None, f"{agent.name}: fatal: {note}"


def run_slot(ctx, brain, slot, data=None):
    """Run a slot. first_success returns the winning output; collect returns [{"agent", "output"}, ...]."""
    reasons, collected = [], []
    for agent in slot.agents:
        ok, out, why = _try_agent(ctx, brain, slot, agent, data)
        if ok:
            if slot.mode == "first_success":
                return out
            collected.append({"agent": agent.name, "output": out})
        elif why:
            reasons.append(why)
    if collected:
        return collected
    if slot.required:
        raise NeedsAttention(f"{brain}.{slot.name}: every agent failed ({'; '.join(reasons)[:600]})", brain, slot.name)
    ctx.flag(f"degraded:{brain}.{slot.name}")
    return None


class Brain:
    """A stage. build(ctx, inputs) -> artifact dict. validate(artifact) -> None or a problem string. A brain whose
    artifact exists and validates is skipped on re-run (resume)."""

    def __init__(self, name, build, validate=None):
        self.name, self.build, self.validate = name, build, validate


def run_brain(ctx, brain, inputs=None, force=False):
    """Run (or resume) one brain and persist its artifact atomically. Returns the artifact."""
    path = ctx.artifact_path(brain.name)
    if path.exists() and not force:
        try:
            art = json.loads(path.read_text(encoding="utf-8"))
            if not brain.validate or not brain.validate(art):
                ctx.record(brain=brain.name, slot="*", agent="resume", status="skipped", note="artifact reused")
                return art
        except ValueError:
            pass
    ctx.check_deadline(brain.name)
    art = brain.build(ctx, inputs)
    problem = brain.validate(art) if brain.validate else None
    if problem:
        raise NeedsAttention(f"{brain.name}: output failed validation ({problem})", brain.name)
    ctx.write_json(path, art)
    return art
