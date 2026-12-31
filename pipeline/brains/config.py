"""brains.json: the single place for limits, fallback order per slot and model names (plan.md 5.1).

load() validates the shape. validate_agents(cfg, registry) checks that every agent named in a slot is implemented;
call it once the brains that own those slots exist.
"""
import json
import pathlib

from pipeline import config

FILE = config.ROOT / "brains.json"
LIMIT_KEYS = {"job_minutes", "llm_calls_per_job", "critic_reroutes_per_brain"}
SLOT_KEYS = {"required", "agents", "mode", "retries"}
MODES = ("first_success", "collect")


class ConfigError(ValueError):
    pass


def check(cfg):
    """Return cfg with defaults filled, or raise ConfigError with every problem found."""
    problems = []
    if not isinstance(cfg, dict):
        raise ConfigError("brains.json must be an object")
    SECTIONS = {"director", "strategist", "writer", "voice", "visuals", "thumbnail", "packaging", "critic", "memory", "notify"}
    extra = set(cfg) - {"limits", "slots", "models", "llm"} - SECTIONS
    if extra:
        problems.append(f"unknown top-level keys {sorted(extra)}")
    for k in SECTIONS & set(cfg):
        if not isinstance(cfg[k], dict):
            problems.append(f"{k} must be an object")
    limits = cfg.get("limits") or {}
    for k in sorted(set(limits) - LIMIT_KEYS):
        problems.append(f"unknown limit {k!r}")
    for k, v in limits.items():
        if k in LIMIT_KEYS and (not isinstance(v, (int, float)) or isinstance(v, bool) or v <= 0):
            problems.append(f"limit {k!r} must be a positive number")
    slots = cfg.get("slots") or {}
    if not isinstance(slots, dict) or not slots:
        problems.append("slots must be a non-empty object")
        slots = {}
    for name, s in slots.items():
        if "." not in name:
            problems.append(f"slot {name!r} must be named <brain>.<slot>")
        if not isinstance(s, dict):
            problems.append(f"slot {name!r} must be an object")
            continue
        for k in sorted(set(s) - SLOT_KEYS):
            problems.append(f"slot {name!r}: unknown key {k!r}")
        agents = s.get("agents")
        if not isinstance(agents, list) or not agents or not all(isinstance(a, str) and a for a in agents):
            problems.append(f"slot {name!r}: agents must be a non-empty list of names")
        elif len(set(agents)) != len(agents):
            problems.append(f"slot {name!r}: an agent is listed twice")
        if not isinstance(s.get("required", True), bool):
            problems.append(f"slot {name!r}: required must be true or false")
        if s.get("mode", "first_success") not in MODES:
            problems.append(f"slot {name!r}: mode must be one of {MODES}")
    llm = cfg.get("llm") or {}
    if not isinstance(llm, dict) or not all(isinstance(x, str) for x in llm.get("order", [])):
        problems.append("llm.order must be a list of provider names")
    if not isinstance(cfg.get("models", {}), dict):
        problems.append("models must be an object")
    if problems:
        raise ConfigError("; ".join(problems))
    out = {"limits": {"job_minutes": 45, "llm_calls_per_job": 60, "critic_reroutes_per_brain": 2, **limits},
           "slots": {n: {"required": True, "mode": "first_success", "retries": 2, **s} for n, s in slots.items()},
           "models": dict(cfg.get("models") or {}), "llm": dict(cfg.get("llm") or {}),
           **{k: dict(cfg[k]) for k in SECTIONS & set(cfg)}}
    return out


def load(path=None):
    p = pathlib.Path(path or FILE)
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"{p.name} not found")
    except ValueError as e:
        raise ConfigError(f"{p.name} is not valid JSON: {e}")
    return check(cfg)


def validate_agents(cfg, registry, slots=None):
    """registry: {agent_name: Agent}. Only slots in `slots` (or all) are checked."""
    missing = []
    for name, s in cfg["slots"].items():
        if slots is not None and name not in slots:
            continue
        missing += [f"{name}:{a}" for a in s["agents"] if a not in registry]
    if missing:
        raise ConfigError(f"agents not implemented: {missing}")
    return True


def slot_from_config(cfg, name, registry, validator=None):
    """Build a core.Slot for slot `name` with agents looked up in registry, in the configured order."""
    from pipeline.brains.core import Slot
    if name not in cfg["slots"]:
        raise ConfigError(f"slot {name!r} is not in brains.json")
    validate_agents(cfg, registry, [name])
    s = cfg["slots"][name]
    return Slot(name.split(".", 1)[1], [registry[a] for a in s["agents"]], required=s["required"], mode=s["mode"],
                validator=validator, retries=s["retries"])


def model_for(cfg, provider, task, env=None):
    """Model name for a provider and task: env var BRAINS_MODEL_<PROVIDER>_<TASK>, else models.<provider>.<task>.
    Never hard-coded (free model lists change). Returns None when not configured."""
    env = env if env is not None else config.env
    key = f"BRAINS_MODEL_{provider}_{task}".upper().replace("-", "_")
    value = (env(key) or "").strip() if callable(env) else ""
    if value:
        return value
    return ((cfg.get("models") or {}).get(provider) or {}).get(task)
