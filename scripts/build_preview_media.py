"""Build the encrypted preview media for the Pages artifact (run by deploy-pages.yml, never committed).

    DIRECTOR_MEDIA_KEY=... GH_TOKEN=... python scripts/build_preview_media.py --out _media

Reads docs/data/previews.json, downloads each current preview from its private draft release, checks its
SHA-256, and writes media/<sha256>.bin (AES-256-GCM). With no key set it writes nothing and exits 0, so the
site still deploys and the cards say the private player is not set up.
"""
import argparse
import json
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline import director_remote as remote  # noqa: E402
from pipeline import preview_media as media  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "Majenayu/YASGU"))
    args = ap.parse_args(argv)
    raw = os.environ.get("DIRECTOR_MEDIA_KEY", "")
    if not raw.strip():
        print("::warning::DIRECTOR_MEDIA_KEY is not set; previews will not play inline.")
        return 0
    try:
        key = media.parse_key(raw)
    except media.MediaError as exc:
        print(f"::error::{exc}")
        return 1
    manifest = remote.load_manifest()
    done = media.build(manifest, args.out, key, lambda e, dest: remote.download_asset(e["asset_tag"], dest, args.repo),
                       lambda e, vid, dest: remote.download_asset(e["asset_tag"], dest, args.repo, name=remote.thumbnail_asset_name(vid)))
    (pathlib.Path(args.out) / "index.json").write_text(json.dumps(sorted(done)), encoding="utf-8")
    print(f"Encrypted {len(done)} preview(s) for private inline playback.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
