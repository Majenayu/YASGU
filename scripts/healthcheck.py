"""Daily health check (plan.md 8, T-03/T-20). Network only here, never in pytest.

    python scripts/healthcheck.py [--out data/health.json] [--public docs/data/health.json]

Checks, by name only (no key values are printed or stored): which provider keys exist, the models each LLM
provider lists, whether every model configured in brains.json is still listed, and whether Edge-TTS and
Wikimedia Commons answer. Exit 1 when a configured model disappeared, a provider with a key is failing, or a required
service is down. The public copy for the Pages "System" strip holds names and ok/down/off only (no secret names).
"""
import argparse
import datetime
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline import config  # noqa: E402
from pipeline.brains import config as bcfg, llm  # noqa: E402

SECRETS = ("GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY", "CF_ACCOUNT_ID", "CF_API_TOKEN", "PEXELS_API_KEY",
           "PIXABAY_API_KEY", "NTFY_TOPIC", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "YOUTUBE_TOKEN", "DIRECTOR_MEDIA_KEY")


def check_edge(timeout=20):
    try:
        import asyncio
        import edge_tts
        voices = asyncio.run(asyncio.wait_for(edge_tts.list_voices(), timeout))
        return {"ok": bool(voices), "voices": len(voices)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}"}


def check_commons():
    try:
        from pipeline.directors import realistic
        realistic.search_commons("clock", limit=1, attempts=2)
        return {"ok": True}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}"}


def run(router=None, env=config.env, edge=check_edge, commons=check_commons, cfg=None):
    cfg = cfg or bcfg.load()
    router = router or llm.LLMRouter(cfg, env=env)
    providers = router.health()
    missing_models = []
    for provider, tasks in (cfg.get("models") or {}).items():
        listed = set((providers.get(provider) or {}).get("models") or [])
        for task, model in (tasks or {}).items():
            if providers.get(provider, {}).get("key") and model not in listed:
                missing_models.append(f"{provider}.{task}={model}")
    report = {"time": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
              "secrets": {k: bool((env(k) or "").strip()) for k in SECRETS},
              "llm": {n: {"key": p["key"], "model_count": len(p["models"]), "error": p["error"],
                          "configured": sorted((cfg.get("models") or {}).get(n, {}).items())} for n, p in providers.items()},
              "missing_models": missing_models, "edge_tts": edge(), "commons": commons()}
    down = [n for n, p in providers.items() if p["key"] and p["error"]]
    report["ok"] = not missing_models and not down and report["edge_tts"]["ok"] and report["commons"]["ok"]
    return report, providers


def summarize(report):
    """Public-safe strip data: one item per service, state ok | down | off (off = no key added, not an error)."""
    items = []
    for name, p in report["llm"].items():
        state = "off" if not p["key"] else ("down" if p["error"] else "ok")
        items.append({"name": name, "kind": "llm", "state": state, "ok": state != "down"})
    for name, key in (("edge_tts", "edge_tts"), ("commons", "commons")):
        state = "ok" if report[key]["ok"] else "down"
        items.append({"name": name, "kind": "service", "state": state, "ok": state == "ok"})
    if report["missing_models"]:
        items.append({"name": "configured models", "kind": "config", "state": "down", "ok": False})
    return {"time": report["time"], "ok": report["ok"], "items": items}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(config.ROOT / "data" / "health.json"))
    ap.add_argument("--public", default=None, help="also write the public summary here (docs/data/health.json)")
    ap.add_argument("--notify", action="store_true", help="notify the owner when something is down")
    ap.add_argument("--list-models", action="store_true", help="print every model id each provider lists")
    args = ap.parse_args(argv)
    report, providers = run()
    pathlib.Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    pathlib.Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    summary = summarize(report)
    if args.public:
        pathlib.Path(args.public).parent.mkdir(parents=True, exist_ok=True)
        pathlib.Path(args.public).write_text(json.dumps(summary, indent=2), encoding="utf-8")
    if args.notify and not report["ok"]:
        from pipeline.brains import notify
        notify.health_failed(summary)
    for name, p in providers.items():
        print(f"{name}: key={'yes' if p['key'] else 'no'} models={len(p['models'])}{' error=' + p['error'] if p['error'] else ''}")
        if args.list_models:
            for m in p["models"]:
                print(f"  {m}")
    print(f"edge_tts ok={report['edge_tts']['ok']} commons ok={report['commons']['ok']}")
    for m in report["missing_models"]:
        print(f"::error::configured model disappeared: {m}")
    for i in summary["items"]:
        if not i["ok"]:
            print(f"::error::{i['name']} is down")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
