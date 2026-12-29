"""Daily run budget (5 hours hard stop) and kill switch.

Budget file: data/budget.json (resets each day).
Kill switch file: data/kill_switch.json (stays on until someone turns it off).
"""
import contextlib
import datetime
import json
import time

from pipeline import config, runlog

FILE = config.ROOT / "data" / "budget.json"
KILL_FILE = config.ROOT / "data" / "kill_switch.json"


class BudgetExceeded(RuntimeError):
    pass


class KillSwitchOn(RuntimeError):
    pass


def _today():
    return datetime.date.today().isoformat()


def _limit_seconds(cfg=None):
    cfg = cfg or config.load()
    return int(float(cfg.get("daily_run_limit_hours", 5)) * 3600)


def _kill_state():
    if KILL_FILE.exists():
        try:
            return bool(json.loads(KILL_FILE.read_text(encoding="utf-8")).get("on"))
        except Exception:
            return True  # corrupted safety state must not silently resume work
    return False


def _write_kill(on):
    KILL_FILE.parent.mkdir(parents=True, exist_ok=True)
    KILL_FILE.write_text(json.dumps({"on": bool(on)}, indent=2), encoding="utf-8")


def _load():
    limit = _limit_seconds()
    if FILE.exists():
        try:
            d = json.loads(FILE.read_text(encoding="utf-8"))
        except Exception:
            d = {}
        if d.get("date") == _today():
            d["limit_seconds"] = limit
            d["kill_switch"] = _kill_state()
            d.setdefault("used_seconds", 0)
            d.setdefault("videos_today", 0)
            return d
    return {
        "date": _today(),
        "used_seconds": 0,
        "limit_seconds": limit,
        "kill_switch": _kill_state(),
        "videos_today": 0,
    }


def _save(d):
    FILE.parent.mkdir(parents=True, exist_ok=True)
    FILE.write_text(json.dumps(d, indent=2), encoding="utf-8")


def status():
    d = _load()
    left = max(0, d["limit_seconds"] - d["used_seconds"])
    target = config.load().get("daily_video_target", 1)
    return {
        **d,
        "left_seconds": left,
        "used_minutes": round(d["used_seconds"] / 60, 1),
        "left_minutes": round(left / 60, 1),
        "daily_video_target": target,
        "can_run": (not d["kill_switch"]) and left > 0,
    }


def add(seconds):
    d = _load()
    d["used_seconds"] += max(0, int(round(seconds)))
    _save(d)
    return status()


def add_video():
    d = _load()
    d["videos_today"] = d.get("videos_today", 0) + 1
    _save(d)
    return status()


def can_run():
    return bool(status()["can_run"])


def ensure_can_run():
    s = status()
    if s["kill_switch"]:
        raise KillSwitchOn("Kill switch is ON. All jobs stopped.")
    if s["left_seconds"] <= 0:
        raise BudgetExceeded("Daily run limit reached. Hard stop.")
    return s


@contextlib.contextmanager
def session(step):
    """Guard one work step: refuse when kill switch is on or budget is over, then charge used time."""
    ensure_can_run()
    t0 = time.monotonic()
    base = _load()["used_seconds"]
    class _Handle:
        @staticmethod
        def check():
            """Call between steps: stops the run when the kill switch is on or the 5-hour limit is hit mid-run."""
            if _kill_state():
                raise KillSwitchOn("Kill switch is ON. Run stopped.")
            if base + (time.monotonic() - t0) >= _limit_seconds():
                raise BudgetExceeded("Daily run limit reached during this run. Hard stop.")
    try:
        yield _Handle
    finally:
        spent = time.monotonic() - t0
        s = add(spent)
        runlog.log(
            "budget",
            work_step=step,
            spent_seconds=round(spent, 2),
            used_seconds=s["used_seconds"],
            left_seconds=s["left_seconds"],
        )


def set_kill(on):
    on = bool(on)
    _write_kill(on)
    d = _load()
    d["kill_switch"] = on
    _save(d)
    runlog.log("kill_switch", on=on)
    return status()
