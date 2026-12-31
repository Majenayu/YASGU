"""Owner notifications (plan.md 10, T-19). Sent only when the owner has added the secret; otherwise nothing happens.

- ntfy (owner decision 3): POST https://ntfy.sh/<NTFY_TOPIC>, body = message, headers Title / Priority / Tags /
  Click (docs.ntfy.sh/publish, checked 2026-12-31: topic names [-_A-Za-z0-9]{1,64}, body up to 4096 bytes, title 1 KB).
  NTFY_SERVER (optional) points at a self-hosted server. The topic name works like a password: it is a secret.
- Telegram: POST https://api.telegram.org/bot<TELEGRAM_BOT_TOKEN>/sendMessage with {chat_id, text}.
The order comes from brains.json notify.channel (default ntfy first). Sending never raises and never logs a secret;
a notification is a convenience, so a failure only returns False.
"""
import re

from pipeline import config, runlog

TIMEOUT = 15
PRIORITY = {"low": "2", "default": "3", "high": "4", "urgent": "5"}
_TOPIC = re.compile(r"^[-_A-Za-z0-9]{1,64}$")
PAGES = "https://majenayu.github.io/YASGU/"


def _ascii(text, limit):
    return " ".join(re.sub(r"[^\x20-\x7e]", " ", str(text or "")).split())[:limit]


def _post(url, data=None, json=None, headers=None):
    import requests
    r = requests.post(url, data=data, json=json, headers=headers or {}, timeout=TIMEOUT)
    return r.status_code


def ntfy(title, message, click=None, priority="default", tags=(), env=config.env, post=_post):
    topic = (env("NTFY_TOPIC") or "").strip()
    if not topic:
        return None
    if not _TOPIC.fullmatch(topic):
        raise ValueError("NTFY_TOPIC must be 1-64 letters, digits, - or _")
    server = (env("NTFY_SERVER") or "https://ntfy.sh").strip().rstrip("/")
    if not server.startswith("https://"):
        raise ValueError("NTFY_SERVER must be https")
    headers = {"Title": _ascii(title, 200), "Priority": PRIORITY.get(priority, "3")}
    if tags:
        headers["Tags"] = _ascii(",".join(tags), 100)
    if click and str(click).startswith("https://"):
        headers["Click"] = _ascii(click, 300)
    status = post(f"{server}/{topic}", data=str(message or "")[:3500].encode("utf-8"), headers=headers)
    return 200 <= int(status) < 300


def telegram(title, message, click=None, env=config.env, post=_post, **_):
    token, chat = (env("TELEGRAM_BOT_TOKEN") or "").strip(), (env("TELEGRAM_CHAT_ID") or "").strip()
    if not (token and chat):
        return None
    text = f"{title}\n{message}" + (f"\n{click}" if click else "")
    status = post(f"https://api.telegram.org/bot{token}/sendMessage",
                  json={"chat_id": chat, "text": text[:4000], "disable_web_page_preview": True})
    return 200 <= int(status) < 300


CHANNELS = {"ntfy": ntfy, "telegram": telegram}


def configured(env=config.env):
    return [n for n, keys in (("ntfy", ("NTFY_TOPIC",)), ("telegram", ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")))
            if all((env(k) or "").strip() for k in keys)]


def send(title, message, click=PAGES, priority="default", tags=(), env=config.env, post=_post, cfg=None, event="notice"):
    """Send through the first configured channel that works. Returns the channel name, or None when nothing was sent."""
    first = ((cfg or {}).get("notify") or {}).get("channel") or "ntfy"
    order = [first] + [c for c in CHANNELS if c != first]
    for name in order:
        fn = CHANNELS.get(name)
        if fn is None:
            continue
        try:
            ok = fn(title, message, click=click, priority=priority, tags=tags, env=env, post=post)
        except Exception as e:  # noqa: BLE001 - never fail the caller; the message names the error type only
            runlog.log("notify_failed", channel=name, what=event, error=type(e).__name__)
            continue
        if ok:
            runlog.log("notify_sent", channel=name, what=event)
            return name
        if ok is False:
            runlog.log("notify_failed", channel=name, what=event, error="http")
    return None


# ---------------- the messages the pipeline sends ----------------

def job_published(status, env=config.env, post=_post):
    """After director-make publishes: ready for a decision, or needs attention (with the reason)."""
    if status.get("published"):
        return send("New video ready for your decision", f"Job {status['job_id']}: {', '.join(status['published'])} ready to watch.",
                    tags=("movie_camera",), env=env, post=post, event="job_ready")
    return send("A new video needs attention", f"Job {status['job_id']}: {status.get('reason') or status.get('status')}",
                priority="high", tags=("warning",), env=env, post=post, event="job_attention")


def upload_outcome(entry, env=config.env, post=_post):
    st = entry.get("status")
    if st == "uploaded":
        return send("Uploaded to YouTube", f"{entry.get('director')} of job {entry.get('job_id')} is on YouTube.",
                    click=entry.get("youtube_url") or PAGES, tags=("white_check_mark",), env=env, post=post, event="uploaded")
    if st == "uncertain":
        return send("Check YouTube before doing anything else", f"{entry.get('director')} of job {entry.get('job_id')}: the upload "
                    "reply was lost. Do not upload again; link the existing video.", priority="urgent", tags=("rotating_light",),
                    env=env, post=post, event="uncertain")
    return None


def health_failed(summary, env=config.env, post=_post):
    bad = [i["name"] for i in summary.get("items", []) if not i["ok"]]
    return send("Health check failed", "Not working: " + ", ".join(bad), priority="high", tags=("red_circle",),
                env=env, post=post, event="health")
