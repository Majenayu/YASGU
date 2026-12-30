"""Run the real dashboard on a free port with ISOLATED data and a SIMULATED YouTube upload.

For trying the Approve & Upload screen safely: no real queue, budget, kill switch, output folder or
YouTube account is touched, and nothing can be published. Everything lives in a temp folder.

    python scripts/preview_sandbox.py [--port 0] [--backend-only]

Prints the URL and a throw-away owner token. --backend-only runs the minimal preview_server app instead.
"""
import argparse
import hashlib
import pathlib
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import os  # noqa: E402

from pipeline import budget, config, previews, queue, runlog, topic_rules, upload  # noqa: E402


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def isolate(tmp):
    queue.FILE = tmp / "queue.json"
    queue.VIEWS_FILE = tmp / "views.json"
    budget.FILE = tmp / "budget.json"
    budget.KILL_FILE = tmp / "kill_switch.json"
    config.LOGS_DIR = tmp / "logs"
    config.OUTPUT_DIR = tmp / "output"
    topic_rules.USED = tmp / "used_topics.json"


def simulate_upload():
    calls = []

    def fake(video_path, title, description, tags=None, privacy="public", made_for_kids=False, category_id="22",
             client_secret=None, thumbnail_path=None, max_retries=8, on_video_id=None):
        vid = "SIM" + hashlib.sha256(pathlib.Path(video_path).read_bytes()).hexdigest()[:8]
        calls.append(vid)
        if on_video_id:
            on_video_id(vid)
        return vid

    def no_youtube(*a, **k):
        raise RuntimeError("Sandbox: no real YouTube connection.")
    upload.upload_video = fake
    upload._youtube_service = no_youtube
    return calls


def make_job(tmp):
    from tests.test_directors import fake_tts  # same fake narration the tests use

    clips = {}
    for name, color in (("stickman", "0x2b6cb0"), ("realistic_footage", "0x2f855a")):
        p = tmp / f"{name}.mp4"
        subprocess.run([config.ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        f"color=c={color}:s=1080x1920:r=10:d=20", "-f", "lavfi", "-i", "sine=f=330:d=20",
                        "-c:v", "libx264", "-c:a", "aac", "-shortest", str(p)], check=True)
        clips[name] = p
    licensed = [{"scene": "s1", "source": "wikimedia_commons", "title": "Sandbox clip", "creator": "Sandbox",
                 "license": "CC0", "license_url": "", "page_url": "https://commons.wikimedia.org/wiki/File:Sandbox.webm"}]

    class Fake:
        def __init__(self, name):
            self.name = name

        def render_job(self, sb, job_dir, out_path, **kw):
            pathlib.Path(out_path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(clips[self.name], out_path)
            return {"sources": licensed if self.name == "realistic_footage" else [{"scene": "s1"}], "notes": "sandbox"}
    previews.get_director = lambda n: Fake(n)
    return previews.create_job(tts=fake_tts, job_id="sandbox1")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--backend-only", action="store_true")
    args = ap.parse_args()
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="yasgu-sandbox-"))
    isolate(tmp)
    runlog.log("sandbox_start")
    calls = simulate_upload()
    token = os.environ.get("YASGU_OWNER_TOKEN") or secrets.token_urlsafe(24)
    os.environ["YASGU_OWNER_TOKEN"] = token
    make_job(tmp)
    port = args.port or free_port()
    import uvicorn
    if args.backend_only:
        from dashboard.preview_server import app
    else:
        from dashboard.app import app
    print(f"SANDBOX http://127.0.0.1:{port}/  (previews at #previews)  data: {tmp}")
    print(f"SANDBOX owner token (throw-away): {token}", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
    print("simulated uploads:", calls)


if __name__ == "__main__":
    main()
