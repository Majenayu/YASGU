"""Config, local .env loader and tool path helpers. Secrets are never printed."""
import datetime
import json
import os
import pathlib
import random
import shutil

ROOT = pathlib.Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
OUTPUT_DIR = ROOT / "output"
LOGS_DIR = ROOT / "logs"
_ENV_LOADED = False


def load_env(path=None, force=False):
    """Load KEY=VALUE pairs from local .env into os.environ.

    Returns only the loaded key names. Values are never printed or logged.
    Existing environment variables are not overwritten unless force=True.
    """
    global _ENV_LOADED
    path = pathlib.Path(path) if path else ROOT / ".env"
    keys = []
    if not path.exists():
        return keys
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if not key or not key.replace("_", "").isalnum():
            continue
        if force or key not in os.environ:
            os.environ[key] = value
        keys.append(key)
    _ENV_LOADED = True
    return keys


def ensure_env():
    if not _ENV_LOADED:
        load_env()
    return _ENV_LOADED


def env(key, default=""):
    """Read one env value. Never log or return it into messages shown to users."""
    ensure_env()
    return os.environ.get(key, default)


def load():
    return json.loads((ROOT / "config.json").read_text(encoding="utf-8"))


def today_voice_language(cfg=None):
    cfg = cfg or load()
    rng = random.Random(datetime.date.today().isoformat() + "-voice")
    lang = rng.choice(cfg["languages"])
    gender = rng.choice(["male", "female"])
    return lang, gender, cfg["voices"][f"{lang}_{gender}"]


def today_niche(cfg=None):
    cfg = cfg or load()
    rng = random.Random("niche-" + datetime.date.today().isoformat())
    return rng.choice(cfg["niches_test"])


def _runtime_exe(name):
    """Find a local ffmpeg/ffprobe binary. Prefers FFMPEG_BIN from .env, then the Freebuff runtime."""
    if name in ("ffmpeg", "ffprobe"):
        override = os.environ.get(f"{name.upper()}_BIN")
        if override and pathlib.Path(override).exists():
            return override
    base = pathlib.Path.home() / ".config" / "freebuff-desktop" / "runtimes" / "ffmpeg"
    hits = sorted(base.glob(f"*/win32-x64/{name}.exe"))
    if hits:
        return str(hits[-1])
    ffmpeg_override = os.environ.get("FFMPEG_BIN")
    if name == "ffprobe" and ffmpeg_override:
        sibling = pathlib.Path(ffmpeg_override).with_name("ffprobe.exe")
        if sibling.exists():
            return str(sibling)
    return shutil.which(name) or name


def ffmpeg_bin():
    ensure_env()
    return _runtime_exe("ffmpeg")


def ffprobe_bin():
    ensure_env()
    return _runtime_exe("ffprobe")
