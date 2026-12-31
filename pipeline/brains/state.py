"""Provider usage state (plan.md 5): requests today, last 429, cooldown. File: data/provider_state.json.

A provider that answered 429 is skipped (AgentError "unavailable") until its cooldown ends. Counters reset per UTC day.
Writes are atomic (temp file + replace). Never stores keys or response bodies.
"""
import datetime
import json
import os
import pathlib
import time
import uuid

from pipeline import config

FILE = config.ROOT / "data" / "provider_state.json"
DEFAULT_COOLDOWN = 60.0


def _today():
    return datetime.datetime.now(datetime.timezone.utc).date().isoformat()


def load(path=None):
    p = pathlib.Path(path or FILE)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def save(data, path=None):
    p = pathlib.Path(path or FILE)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, p)


def _slot(data, provider):
    s = data.setdefault(str(provider), {})
    if s.get("date") != _today():
        s.update(date=_today(), requests_today=0)
    s.setdefault("requests_today", 0)
    return s


def cooldown_left(provider, now=None, path=None):
    """Seconds until the provider may be used again (0 when available)."""
    now = time.time() if now is None else now
    s = load(path).get(str(provider)) or {}
    return max(0.0, float(s.get("cooldown_until") or 0) - now)


def available(provider, daily_limit=None, now=None, path=None):
    data = load(path)
    s = data.get(str(provider)) or {}
    if cooldown_left(provider, now, path) > 0:
        return False
    if daily_limit is not None and s.get("date") == _today() and int(s.get("requests_today", 0)) >= int(daily_limit):
        return False
    return True


def record_request(provider, path=None):
    data = load(path)
    s = _slot(data, provider)
    s["requests_today"] = int(s["requests_today"]) + 1
    save(data, path)
    return s


def record_429(provider, retry_after=None, now=None, path=None):
    now = time.time() if now is None else now
    try:
        wait = float(retry_after) if retry_after is not None else DEFAULT_COOLDOWN
    except (TypeError, ValueError):
        wait = DEFAULT_COOLDOWN
    data = load(path)
    s = _slot(data, provider)
    s["last_429"] = now
    s["cooldown_until"] = now + max(1.0, wait)
    save(data, path)
    return s
