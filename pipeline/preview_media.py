"""Private inline playback on GitHub Pages without a backend.

Pages is public, so a preview video can never be placed there as-is. Instead the Pages deploy job encrypts each
current preview with AES-256-GCM and ships only the ciphertext in the Pages artifact (never committed to git, so old
or rejected versions disappear with the next deploy). The key is the repository Actions variable
DIRECTOR_MEDIA_KEY, which GitHub only shows to repository collaborators. The owner's authorized device reads it
through the GitHub API with its own token, decrypts in the browser, checks the SHA-256 of the result against the
version on the card, and only then plays it.

File format (media/<sha256>.bin): b"YPV1" + 12-byte nonce + ciphertext||tag. Additional data = the video sha256
(ASCII hex), so a file cannot be swapped for another version without failing authentication.
"""
import base64
import hashlib
import os
import pathlib
import re

MAGIC = b"YPV1"
_SHA = re.compile(r"^[0-9a-f]{64}$")


class MediaError(ValueError):
    pass


def parse_key(text):
    """32-byte key, base64url (with or without padding)."""
    raw = str(text or "").strip()
    if not raw:
        raise MediaError("DIRECTOR_MEDIA_KEY is not set.")
    try:
        key = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    except (ValueError, TypeError) as exc:
        raise MediaError("DIRECTOR_MEDIA_KEY is not valid base64url.") from exc
    if len(key) != 32:
        raise MediaError("DIRECTOR_MEDIA_KEY must be 32 bytes.")
    return key


def new_key():
    return base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("=")


def media_name(sha256):
    sha = str(sha256).lower()
    if not _SHA.fullmatch(sha):
        raise MediaError("Invalid video SHA-256.")
    return f"{sha}.bin"


def encrypt(data, sha256, key):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if hashlib.sha256(data).hexdigest() != sha256:
        raise MediaError("Video bytes do not match the approved SHA-256; refusing to publish them.")
    nonce = os.urandom(12)
    return MAGIC + nonce + AESGCM(key).encrypt(nonce, data, sha256.encode())


def decrypt(blob, sha256, key):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if blob[:4] != MAGIC:
        raise MediaError("Not a YASGU preview file.")
    data = AESGCM(key).decrypt(blob[4:16], blob[16:], sha256.encode())
    if hashlib.sha256(data).hexdigest() != sha256:
        raise MediaError("Decrypted video does not match its SHA-256.")
    return data


def build(manifest, out_dir, key, fetch, fetch_thumb=None):
    """Encrypt every current preview in the manifest into out_dir. fetch(entry, dest_path) downloads the video;
    fetch_thumb(entry, variant_id, dest_path) downloads a thumbnail variant (same format, keyed by the image sha256,
    decrypted by the Pages JS as image/jpeg). Returns {sha256: filename}. Entries already uploaded are skipped."""
    out_dir = pathlib.Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    done = {}
    for e in manifest.get("entries", []):
        if e.get("status") == "uploaded":
            continue
        sha = str(e.get("sha256", "")).lower()
        name = media_name(sha)
        tmp = out_dir / (name + ".mp4.part")
        try:
            fetch(e, tmp)
            data = tmp.read_bytes()
        finally:
            tmp.unlink(missing_ok=True)
        (out_dir / name).write_bytes(encrypt(data, sha, key))
        done[sha] = name
        for v in ((e.get("thumbnails") or {}).get("variants") or []) if fetch_thumb else []:
            tsha = str(v.get("sha256", "")).lower()
            tname = media_name(tsha)
            ttmp = out_dir / (tname + ".jpg.part")
            try:
                fetch_thumb(e, v["id"], ttmp)
                (out_dir / tname).write_bytes(encrypt(ttmp.read_bytes(), tsha, key))
                done[tsha] = tname
            except Exception:  # noqa: BLE001 - a missing thumbnail never blocks the video player
                pass
            finally:
                ttmp.unlink(missing_ok=True)
    return done
