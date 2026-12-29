"""Fail if a secret could be committed or published. Prints file names and rule names only, never values.
Scans every file git would add (tracked + untracked, minus .gitignore).
    python scripts/check_secrets.py
Exit 0 = clean, 1 = problem found.
"""
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
BAD_NAMES = re.compile(r"(^|/)(\.env(\..+)?|client_secret.*\.json|youtube_token.*\.json|.*token.*\.json)$", re.I)
ALLOWED_NAMES = {".env.example"}
RULES = {
    "google api key": re.compile(r"AIza[0-9A-Za-z_\-]{35}"),
    "google oauth client secret": re.compile(r"GOCSPX-[0-9A-Za-z_\-]{10,}"),
    "google access token": re.compile(r"ya29\.[0-9A-Za-z_\-]{20,}"),
    "google refresh token": re.compile(r"1//0[0-9A-Za-z_\-]{30,}"),
    "json refresh_token value": re.compile(r'"refresh_token"\s*:\s*"[^"\s]{8,}"'),
    "json client_secret value": re.compile(r'"client_secret"\s*:\s*"[^"\s]{8,}"'),
    "openrouter key": re.compile(r"sk-or-v1-[0-9a-f]{20,}"),
    "github token": re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}"),
    "key assigned in text": re.compile(r"(PEXELS|PIXABAY|OPENROUTER)_API_KEY[ \t]*=[ \t]*[\"']?[A-Za-z0-9_\-]{16,}"),
    "private key block": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
}


def candidate_files():
    try:
        out = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            cwd=ROOT, capture_output=True, check=True,
        ).stdout.decode("utf-8", "replace")
        return [p for p in out.split("\0") if p]
    except (OSError, subprocess.CalledProcessError):
        skip = {".git", "node_modules", "output", "logs", ".venv"}
        return [str(p.relative_to(ROOT)).replace("\\", "/") for p in ROOT.rglob("*")
                if p.is_file() and not (set(p.relative_to(ROOT).parts) & skip)]


def main():
    problems = []
    for rel in candidate_files():
        name = rel.replace("\\", "/")
        if name.split("/")[-1] not in ALLOWED_NAMES and BAD_NAMES.search(name):
            problems.append((name, "secret-like file name would be committed"))
            continue
        path = ROOT / rel
        if name == "scripts/check_secrets.py" or not path.is_file() or path.stat().st_size > 2_000_000:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for rule, rx in RULES.items():
            if rx.search(text):
                problems.append((name, rule))
    for name, why in problems:
        print(f"SECRET RISK: {name}: {why}")
    print("check_secrets: " + ("FAILED" if problems else "clean"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())