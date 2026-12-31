"""Private inline playback on Pages: encryption format, media build, deploy workflow, refusal notices, and the
real-browser check (mocked GitHub API, real encrypted videos, real decoding, seeking and playback)."""
import base64
import hashlib
import json
import os
import pathlib
import shutil
import subprocess

import pytest
import yaml

from pipeline import config, director_remote as remote, preview_media as media
from scripts import build_preview_media

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _clip(path, color, seconds=20):
    subprocess.run([config.ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"color=c={color}:s=1080x1920:r=10:d={seconds}", "-f", "lavfi", "-i", f"sine=f=330:d={seconds}",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-c:a", "aac", "-shortest", str(path)],
                   check=True)
    return path


@pytest.fixture(scope="module")
def videos(tmp_path_factory):
    d = tmp_path_factory.mktemp("player")
    out = {}
    for name, color in (("s1", "0x2b6cb0"), ("s2", "0x805ad5"), ("r1", "0x2f855a"), ("r2", "0xc05621")):
        p = _clip(d / f"{name}.mp4", color)
        out[name] = (p, hashlib.sha256(p.read_bytes()).hexdigest())
    return out


# ---------------- format ----------------

def test_key_parsing():
    k = media.new_key()
    assert len(media.parse_key(k)) == 32 and "=" not in k
    for bad in ("", "abc", base64.urlsafe_b64encode(b"x" * 16).decode()):
        with pytest.raises(media.MediaError):
            media.parse_key(bad)


def test_round_trip_and_binding(videos):
    key = media.parse_key(media.new_key())
    data = videos["s1"][0].read_bytes()
    sha = videos["s1"][1]
    blob = media.encrypt(data, sha, key)
    assert blob[:4] == b"YPV1" and data not in blob and len(blob) == len(data) + 4 + 12 + 16
    assert media.decrypt(blob, sha, key) == data
    with pytest.raises(Exception):
        media.decrypt(blob, videos["s2"][1], key)  # bound to its own version
    with pytest.raises(Exception):
        media.decrypt(blob, sha, media.parse_key(media.new_key()))  # wrong key
    tampered = bytearray(blob)
    tampered[100] ^= 1
    with pytest.raises(Exception):
        media.decrypt(bytes(tampered), sha, key)
    with pytest.raises(media.MediaError):
        media.encrypt(data + b"x", sha, key)  # never encrypts bytes that are not the approved version


def test_build_encrypts_current_previews_and_skips_uploaded(videos, tmp_path):
    key = media.parse_key(media.new_key())
    files = {videos["s1"][1]: videos["s1"][0], videos["r1"][1]: videos["r1"][0], videos["r2"][1]: videos["r2"][0]}
    manifest = {"entries": [{"sha256": videos["s1"][1], "status": "awaiting_review"},
                            {"sha256": videos["r1"][1], "status": "rejected"},
                            {"sha256": videos["r2"][1], "status": "uploaded"}]}
    done = media.build(manifest, tmp_path / "m", key, lambda e, dest: shutil.copyfile(files[e["sha256"]], dest))
    assert set(done) == {videos["s1"][1], videos["r1"][1]}
    assert sorted(p.name for p in (tmp_path / "m").iterdir()) == sorted(f"{s}.bin" for s in done)  # no plain .mp4 left
    for s in done:
        assert media.decrypt((tmp_path / "m" / f"{s}.bin").read_bytes(), s, key) == files[s].read_bytes()


def test_build_refuses_a_download_that_does_not_match(videos, tmp_path):
    key = media.parse_key(media.new_key())
    manifest = {"entries": [{"sha256": videos["s1"][1], "status": "awaiting_review"}]}
    with pytest.raises(media.MediaError):
        media.build(manifest, tmp_path / "m", key, lambda e, dest: shutil.copyfile(videos["s2"][0], dest))
    assert not list((tmp_path / "m").glob("*.bin")) and not list((tmp_path / "m").glob("*.mp4*"))


def test_build_script_without_key_deploys_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("DIRECTOR_MEDIA_KEY", raising=False)
    assert build_preview_media.main(["--out", str(tmp_path / "m")]) == 0
    assert "not set" in capsys.readouterr().out and not (tmp_path / "m").exists()
    monkeypatch.setenv("DIRECTOR_MEDIA_KEY", "bad")
    assert build_preview_media.main(["--out", str(tmp_path / "m")]) == 1


def test_build_script_uses_the_draft_release_download(videos, tmp_path, monkeypatch):
    key = media.new_key()
    path = tmp_path / "previews.json"
    monkeypatch.setattr(remote, "MANIFEST", path)
    remote.save_manifest({"schema": 1, "entries": [{"job_id": "j", "director": "stickman", "sha256": videos["s1"][1],
                                                     "asset_tag": "preview-j-stickman-x", "status": "awaiting_review"}]})
    seen = []
    monkeypatch.setattr(remote, "download_asset", lambda tag, dest, repo=None: (seen.append(tag), shutil.copyfile(videos["s1"][0], dest)))
    monkeypatch.setenv("DIRECTOR_MEDIA_KEY", key)
    assert build_preview_media.main(["--out", str(tmp_path / "m")]) == 0
    assert seen == ["preview-j-stickman-x"] and json.loads((tmp_path / "m" / "index.json").read_text()) == [videos["s1"][1]]


# ---------------- deploy workflow ----------------

def test_deploy_builds_media_in_a_separate_job_and_never_commits_it():
    wf = yaml.safe_load((ROOT / ".github/workflows/deploy-pages.yml").read_text(encoding="utf-8"))
    jobs = wf["jobs"]
    assert jobs["deploy"]["needs"] == "media" and "!cancelled()" in jobs["deploy"]["if"]
    assert jobs["media"]["permissions"] == {"contents": "write"}  # drafts are listed only with push access
    assert wf["permissions"]["contents"] == "read"  # the deploy job itself keeps read-only contents
    media_steps = jobs["media"]["steps"]
    assert any("build_preview_media.py" in s.get("run", "") for s in media_steps)
    env = next(s for s in media_steps if "build_preview_media.py" in s.get("run", ""))["env"]
    assert env["DIRECTOR_MEDIA_KEY"] == "${{ vars.DIRECTOR_MEDIA_KEY }}"
    assert all("git push" not in s.get("run", "") and "git commit" not in s.get("run", "") for j in jobs.values() for s in j["steps"])
    dl = next(s for s in jobs["deploy"]["steps"] if "download-artifact" in s.get("uses", ""))
    assert dl["with"]["path"] == "docs/media"
    assert "docs/media/" in (ROOT / ".gitignore").read_text(encoding="utf-8")


# ---------------- refusal notices ----------------

def test_refusal_reason_is_recorded_on_the_card(tmp_path, monkeypatch):
    path = tmp_path / "previews.json"
    monkeypatch.setattr(remote, "MANIFEST", path)
    remote.save_manifest({"schema": 1, "entries": [{"job_id": "j", "director": "stickman", "sha256": "a" * 64, "status": "awaiting_review"}]})
    n = remote.record_notice("j", "stickman", "77", "reserve", "Kill switch is ON.\nAll jobs stopped. Nothing was uploaded.")
    assert n["run_id"] == "77" and "\n" not in n["message"]
    assert remote.load_manifest()["entries"][0]["notice"]["message"].startswith("Kill switch is ON.")
    assert remote.record_notice("../x", "stickman", "1", "reserve", "x") is None
    assert remote.record_notice("j", "anime", "1", "reserve", "x") is None


def test_review_script_records_refusals(tmp_path, monkeypatch):
    from scripts import director_review as script
    path = tmp_path / "previews.json"
    monkeypatch.setattr(remote, "MANIFEST", path)
    sha = "b" * 64
    remote.save_manifest({"schema": 1, "entries": [{"job_id": "j1", "director": "stickman", "sha256": sha, "status": "awaiting_review"}]})
    for k, v in dict(JOB_ID="j1", DIRECTOR="stickman", VIDEO_SHA256=sha, GITHUB_RUN_ID="901", STANDING_RIGHTS_EVIDENCE="",
                     RIGHTS_EVIDENCE="", COMMERCIAL_USE="false").items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    assert script.main(["reserve"]) == 1
    notice = remote.load_manifest()["entries"][0]["notice"]
    assert notice["run_id"] == "901" and "rights attestation" in notice["message"] and "Nothing was uploaded" in notice["message"]


# ---------------- pages files ----------------

def test_pages_csp_allows_blob_media_and_nothing_external():
    home = (ROOT / "docs/index.html").read_text(encoding="utf-8")
    assert "media-src blob:" in home and "connect-src 'self' https://api.github.com;" in home and "script-src 'self'" in home
    js = (ROOT / "docs/director.js").read_text(encoding="utf-8")
    assert "playsinline" in js and "controls" in js and "crypto.subtle.decrypt" in js and 'crypto.subtle.digest("SHA-256"' in js
    assert "DIRECTOR_MEDIA_KEY" in js and js.count("localStorage.setItem") == 2 and "localStorage.setItem(VER_KEY" in js and "localStorage.setItem(THEME_KEY" in js  # only cache version and theme are stored; the key stays in memory
    assert "check-runs" not in js and "watch_url" not in js and "target=\"_blank\" rel=\"noopener noreferrer\">▶" not in js
    auth = (ROOT / "docs/authorize.html").read_text(encoding="utf-8")
    assert "variables=read" in auth and "target_name=Majenayu" in auth


# ---------------- real browser ----------------

def _chrome():
    for c in (os.environ.get("CHROME_BIN"), shutil.which("google-chrome"), shutil.which("chromium"), shutil.which("chrome"),
              r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"):
        if c and pathlib.Path(c).exists():
            return c
    return None


def test_director_screen_and_inline_player_in_a_real_browser(videos, tmp_path):
    chrome, node = _chrome(), shutil.which("node")
    if not (chrome and node):
        pytest.skip("Chrome and node are needed for the browser check")
    docs = tmp_path / "docs"
    shutil.copytree(ROOT / "docs", docs, ignore=shutil.ignore_patterns("media"))
    key = media.new_key()
    k = media.parse_key(key)
    (docs / "media").mkdir()
    for name in ("s1", "s2", "r1", "r2"):
        p, sha = videos[name]
        (docs / "media" / f"{sha}.bin").write_bytes(media.encrypt(p.read_bytes(), sha, k))
    import io
    from PIL import Image
    thumbs = []
    for color in ((240, 147, 43), (47, 191, 113), (90, 120, 230)):  # thumbnails are encrypted like videos (plan.md 6.6)
        buf = io.BytesIO()
        Image.new("RGB", (1280, 720), color).save(buf, "JPEG")
        data = buf.getvalue()
        sha = hashlib.sha256(data).hexdigest()
        (docs / "media" / f"{sha}.bin").write_bytes(media.encrypt(data, sha, k))
        thumbs.append(sha)
    fixture = tmp_path / "fixture.json"
    fixture.write_text(json.dumps({"key": key, "clips": {"stickman": [videos["s1"][1], videos["s2"][1]],
                                                         "realistic_footage": [videos["r1"][1], videos["r2"][1]]},
                                   "thumbs": {"stickman": thumbs}}))
    out = pathlib.Path(os.environ.get("YASGU_UI_SHOTS") or tmp_path / "shots")
    r = subprocess.run([node, str(ROOT / "tests/ui/director_ui_check.mjs"), chrome, str(docs), str(out), str(fixture)],
                       capture_output=True, text=True, timeout=420)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-1500:]
    assert "checks passed" in r.stdout and (out / "mobile-player.png").exists() and (out / "desktop-player.png").exists()
