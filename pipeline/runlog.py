"""Step logger. Writes JSON lines with time to logs/YYYY-MM-DD.log. Secret-like fields are masked."""
import datetime
import json

from pipeline import config

_SECRET_WORDS = ("key", "token", "secret", "password", "authorization")


def _clean(fields):
    out = {}
    for k, v in fields.items():
        if any(w in str(k).lower() for w in _SECRET_WORDS):
            out[k] = "***"
        else:
            out[k] = v
    return out


def log(step, **fields):
    entry = {
        "time": datetime.datetime.now().isoformat(timespec="seconds"),
        "step": step,
        **_clean(fields),
    }
    try:
        config.LOGS_DIR.mkdir(parents=True, exist_ok=True)
        path = config.LOGS_DIR / f"{datetime.date.today().isoformat()}.log"
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    except OSError:
        pass
    return entry
