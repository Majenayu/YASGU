"""Copy one secret to the clipboard so you can paste it into GitHub (Settings > Secrets). Never prints it.
    python scripts/copy_secret.py token     -> YOUTUBE_TOKEN        (data/youtube_token.json)
    python scripts/copy_secret.py client    -> YOUTUBE_CLIENT_SECRET (client_secret.json)
    python scripts/copy_secret.py env NAME  -> value of NAME from your local .env
"""
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main(argv):
    if not argv or argv[0] not in ("token", "client", "env"):
        print(__doc__)
        return 1
    if argv[0] == "env":
        from pipeline import config
        if len(argv) < 2:
            print("Give the key name, for example: env PEXELS_API_KEY")
            return 1
        value, label = config.env(argv[1]), argv[1]
    else:
        path = ROOT / ("data/youtube_token.json" if argv[0] == "token" else "client_secret.json")
        value = path.read_text(encoding="utf-8").strip() if path.exists() else ""
        label = "YOUTUBE_TOKEN" if argv[0] == "token" else "YOUTUBE_CLIENT_SECRET"
    if not value:
        print(f"Nothing to copy for {label}: file or value is missing.")
        return 1
    subprocess.run(["clip"], input=value.encode("utf-16le"), check=True, shell=True)
    print(f"Copied {label} to the clipboard ({len(value)} characters). Paste it into GitHub, then copy something else.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))