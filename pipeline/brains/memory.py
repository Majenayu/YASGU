"""Memory brain (plan.md 6.9, T-22): learn which styles work on this channel.

Store: data/memory/videos.json, one record per uploaded video: job, director, topic, the style arms chosen for it
(hook, title, thumbnail layout), the hook and title text, persona, the thumbnail variant, the YouTube id, and views
at 48 h and 7 d (filled by scripts/sync_views.py, which already reads views).

Agents:
- stats_collector: record_upload() when an upload finishes (director_review.py), update_views() on every view sync.
- style_bandit: epsilon-greedy with epsilon 0.2 (the exploration rate niche.py already used) per style dimension.
  The reward is views at 7 d, else at 48 h. Until MIN_SIGNAL videos have a reward every choice is exploration
  (about 20 videos are needed before the signal is worth trusting, plan.md 6.9).
- exemplar_picker: the channel's top hooks and titles by views, given to the Writer and Packaging prompts as
  few-shot examples.
Everything here is public-safe (no secrets); the file is committed with the other data/ state.
"""
import datetime
import json
import pathlib

from pipeline import config

FILE = config.ROOT / "data" / "memory" / "videos.json"
EPSILON = 0.2
MIN_SIGNAL = 20
ARMS = {
    "hook": ("question", "number", "surprise", "story"),
    "title": ("question", "number", "statement"),
    "thumb_layout": ("subject_right", "subject_left", "center_object"),
}
NUMBER_WORDS = set("one two three four five six seven eight nine ten eleven twelve twenty thirty hundred thousand million billion".split())


def load(path=None):
    p = pathlib.Path(path or FILE)
    try:
        data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
    except ValueError:
        return []
    return data if isinstance(data, list) else []


def save(records, path=None):
    p = pathlib.Path(path or FILE)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(records, indent=1, ensure_ascii=False), encoding="utf-8")


def reward(r):
    v = r.get("views_7d")
    return v if v is not None else r.get("views_48h")


def choose(dim, rng, records=None, epsilon=EPSILON, min_signal=MIN_SIGNAL):
    """(arm, how): how is explore or exploit. Deterministic for a seeded rng."""
    arms = ARMS[dim]
    records = load() if records is None else records
    scored = [r for r in records if reward(r) is not None and (r.get("styles") or {}).get(dim) in arms]
    if len(scored) < min_signal or rng.random() < epsilon:
        return rng.choice(arms), "explore"
    means = {}
    for a in arms:
        vals = [reward(r) for r in scored if r["styles"][dim] == a]
        if vals:
            means[a] = sum(vals) / len(vals)
    if not means:
        return rng.choice(arms), "explore"
    return max(arms, key=lambda a: (means.get(a, -1), -arms.index(a))), "exploit"


def styles_for(ctx, records=None):
    """One arm per dimension for this job, recorded in the trace."""
    records = load() if records is None else records
    out = {}
    for dim in ARMS:
        arm, how = choose(dim, ctx.rng("memory", dim), records)
        out[dim] = arm
        ctx.record(brain="memory", slot="style_bandit", agent="style_bandit", provider="local", status="ok", note=f"{dim}={arm} ({how})")
    return out


def exemplars(kind, records=None, n=5):
    """Top hooks or titles by views (kind: hook | title). Empty until there are rewarded videos."""
    records = load() if records is None else records
    ranked = sorted((r for r in records if reward(r) is not None and r.get(kind)), key=lambda r: -reward(r))
    out = []
    for r in ranked:
        if r[kind] not in out:
            out.append(r[kind])
        if len(out) >= n:
            break
    return out


def hook_matches(hook, style):
    words = {w.strip(".,!?").lower() for w in hook.split()}
    if style == "question":
        return hook.strip().endswith("?")
    if style == "number":
        return any(w.isdigit() for w in words) or bool(words & NUMBER_WORDS)
    if style == "surprise":
        return any(w in words for w in ("actually", "secretly", "never", "really", "surprising", "weird", "strange"))
    if style == "story":
        return any(w in words for w in ("once", "when", "imagine", "picture", "back"))
    return False


def pick_hook(hooks, style):
    """The first brief hook that fits the chosen style, else the first hook."""
    return next((h for h in hooks if hook_matches(h, style)), hooks[0])


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def record_upload(entry, path=None, now=None):
    """stats_collector: one record per uploaded video (manifest entry after finish_upload)."""
    vid = entry.get("youtube_video_id")
    if not vid:
        return None
    records = load(path)
    if any(r.get("youtube_video_id") == vid for r in records):
        return None
    meta = entry.get("meta") or {}
    script = str(entry.get("script") or "")
    hook = script.split(". ")[0].split("? ")[0].strip()
    rec = {"job_id": entry.get("job_id"), "director": entry.get("director"), "topic": entry.get("topic"),
           "styles": {k: v for k, v in (entry.get("styles") or {}).items() if k in ARMS and v in ARMS[k]},
           "hook": hook[:160] or None, "title": str(meta.get("title") or "").replace(" #Shorts", "")[:100] or None,
           "voice": entry.get("voice"), "thumbnail": (entry.get("thumbnails") or {}).get("chosen"),
           "youtube_video_id": vid, "uploaded_at": (now or _now()).isoformat(timespec="seconds"),
           "views_48h": None, "views_7d": None}
    records.append(rec)
    save(records, path)
    return rec


def update_views(items, path=None, now=None):
    """stats_collector (sync-views hook): fill views at 48 h and 7 d from the queue items' latest view counts."""
    now = now or _now()
    records = load(path)
    by_id = {i.get("youtube_video_id"): i for i in items if i.get("youtube_video_id") and i.get("views") is not None}
    changed = 0
    for r in records:
        item = by_id.get(r.get("youtube_video_id"))
        if not item:
            continue
        try:
            age = (now - datetime.datetime.fromisoformat(r["uploaded_at"])).total_seconds() / 3600
        except (KeyError, ValueError, TypeError):
            continue
        views = int(item["views"])
        if age >= 48 and r.get("views_48h") is None:
            r["views_48h"], changed = views, changed + 1
        if age >= 168 and r.get("views_7d") is None:
            r["views_7d"], changed = views, changed + 1
    if changed:
        save(records, path)
    return changed
