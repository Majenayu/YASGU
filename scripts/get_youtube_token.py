"""Local one-time YouTube login. Opens a browser, saves the token to data/youtube_token.json.

Steps for Majen (local computer only):
1. Put client_secret.json (Google OAuth Desktop app) in the project folder.
2. Run: python scripts/get_youtube_token.py
3. Sign in with the Google account that owns the awesomecontents channel and allow access.
4. The token is saved to data/youtube_token.json (gitignored). Copy its FULL text into the
   GitHub secret YOUTUBE_TOKEN. Never share or commit it.
"""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline import upload  # noqa: E402


def main():
    upload.TOKEN_FILE.unlink(missing_ok=True)
    creds = upload._get_creds()
    upload._save_token(creds)
    data = json.loads(upload.TOKEN_FILE.read_text(encoding="utf-8"))
    print("Token saved:", upload.TOKEN_FILE)
    print("Has refresh token:", bool(data.get("refresh_token")))
    print("Scopes:", " ".join(data.get("scopes", [])))
    print("Next: copy the FULL text of data/youtube_token.json into the GitHub secret YOUTUBE_TOKEN.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
