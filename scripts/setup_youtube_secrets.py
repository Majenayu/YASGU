"""Prepare YouTube auth files in CI from GitHub Secrets. Never prints secret values.

Reads env YOUTUBE_TOKEN and YOUTUBE_CLIENT_SECRET (JSON text), validates them, and writes
data/youtube_token.json and client_secret.json (both gitignored). Prints only booleans.

    python scripts/setup_youtube_secrets.py --require-token
"""
import argparse
import json
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--require-token", action="store_true")
    args = ap.parse_args(argv)
    token = os.environ.get("YOUTUBE_TOKEN", "").strip()
    secret = os.environ.get("YOUTUBE_CLIENT_SECRET", "").strip()
    ok_token, ok_secret = False, False
    if token:
        try:
            data = json.loads(token)
            if isinstance(data, dict):
                (ROOT / "data").mkdir(parents=True, exist_ok=True)
                (ROOT / "data" / "youtube_token.json").write_text(token, encoding="utf-8")
                ok_token = True
        except ValueError:
            print("ERROR: YOUTUBE_TOKEN secret is not valid JSON.")
    if secret:
        try:
            data = json.loads(secret)
            if isinstance(data, dict):
                (ROOT / "client_secret.json").write_text(secret, encoding="utf-8")
                ok_secret = True
        except ValueError:
            print("ERROR: YOUTUBE_CLIENT_SECRET secret is not valid JSON.")
    print(f"token_ready={ok_token} client_secret_ready={ok_secret}")
    if args.require_token and not ok_token:
        print("ERROR: YOUTUBE_TOKEN secret is missing or invalid. Add it in GitHub repository secrets.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
