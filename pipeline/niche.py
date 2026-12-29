"""Niche choice: test every niche first, then let views decide.
Phase 1 (explore): any niche with fewer than min_videos_per_niche uploaded videos is tested first
  (least tested first, ties broken by a date-seeded random pick).
Phase 2 (exploit): the niche with the most average views per video wins. A fraction of days
  (explore_ratio, default 20 percent) still tries another niche so the data stays fresh.
Views come from data/views.json (sync_views). Config: config.json "niche_strategy".
"""
import datetime
import random
from pipeline import config, queue

DEFAULTS = {"min_videos_per_niche": 2, "explore_ratio": 0.2}


def pick_niche(today=None, cfg=None):
    """Return (niche, reason)."""
    cfg = cfg or config.load()
    today = today or datetime.date.today()
    niches = list(cfg.get("niches_test", []))
    if not niches:
        return "facts", "no niches configured"
    strat = {**DEFAULTS, **cfg.get("niche_strategy", {})}
    rng = random.Random(f"niche-{today.isoformat()}")
    uploaded = {n: 0 for n in niches}
    for i in queue.list_items():
        if i.get("youtube_video_id") and i.get("niche") in uploaded:
            uploaded[i["niche"]] += 1
    views = {r["niche"]: r for r in queue.niche_stats()}
    need = [n for n in niches if uploaded[n] < int(strat["min_videos_per_niche"])]
    if need:
        low = min(uploaded[n] for n in need)
        pool = [n for n in need if uploaded[n] == low]
        return rng.choice(pool), f"testing phase: {low} uploaded video(s) in this niche so far"
    def avg(n):
        r = views.get(n)
        return (r["total_views"] / max(1, r["videos"])) if r else 0.0
    ranked = sorted(niches, key=avg, reverse=True)
    winner = ranked[0]
    if rng.random() < float(strat["explore_ratio"]) and len(ranked) > 1:
        other = rng.choice(ranked[1:])
        return other, f"explore day (winner is {winner})"
    return winner, f"winner by average views ({avg(winner):.0f} per video)"