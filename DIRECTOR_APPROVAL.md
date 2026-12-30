# Director preview approval and upload

The Pages home (`docs/index.html`) shows only the current **Stickman** and **Realistic footage** previews. Each is decided on its
own. Old screens (Today, review, queue, history) are hidden, not deleted: the previous home is kept as `docs/studio.html` (used by the
local dashboard) and all data files are untouched.

## What a decision does
| Tap | Effect |
| --- | --- |
| **Approve and upload** | One tap, no confirm. Dispatches `director-review.yml` for that exact video; the workflow uploads it to YouTube. The button says what happens (public, on the channel). |
| **Reject** | Records the rejection. That video can never be uploaded; only Regenerate brings the version back. |
| **Regenerate** | Dispatches `director-regenerate.yml`: renders only that director again from the stored job bundle and replaces it with a new **pending** version (generation + 1) that needs a new approval. |

The decision UI shows no hashes, tokens or workflow forms. The page keeps the hash and generation internally and sends them with the
request, so a decision applies only to the video that was on screen. Progress (sent, checks and upload, finished) and results (YouTube
link or the refusal reason) appear on the card.

## Watching privately
Previews are **draft GitHub releases** (visible only to people with write access). "Watch privately" opens that page; you are already signed in to GitHub there.
Pages cannot stream the video itself without exposing it, and a backend-free page cannot read private release assets without a token that
can also write code, so this is the closest private option without a server.

## Sign-in (Pages + Actions only)
GitHub OAuth needs a server-side secret and GitHub's token endpoints do not allow browser calls, so the page cannot do a real login.
Instead there is a **one-time, separate** page, `authorize.html` (own script, strict CSP, never shows previews):
1. Tap **Create access on GitHub** (pre-filled fine-grained token page). Choose repository `YASGU` only, Actions: Read and write, 90 days.
2. Paste the token once and tap **Authorize**. The page checks with GitHub that it belongs to an approved owner account and can reach the workflow, then saves it in this browser's `localStorage`.
3. Back on the previews, taps just work. **Remove this device** deletes it.

Limits to know:
- The token lives in this browser. Anything that can run script on this origin could read it; the pages use a strict CSP and no third-party scripts. Its power is limited to Actions on this repo, it expires, and it can be revoked at github.com/settings/personal-access-tokens.
- The token alone cannot upload: workflows run only from `main`, only for the owner accounts in the job `if`, and still enforce hash, rights, kill switch, daily budget, reservation commit and duplicate protection.
- The first approval after setup needs the rights attestation below.

## Rights (no shortcut)
`_check_series_rights` still runs. The owner sets the attestation **once** as repository variable `DIRECTOR_RIGHTS_EVIDENCE` (a short reference to
the narration-voice and footage licence evidence). The workflow uses it as the commercial-use attestation for every approval and stores it with the queue item.
If it is missing the approval is refused with a clear message and nothing is uploaded. Footage credits must also be complete.

## Cache refresh
`sw.js` is now a retired service worker that deletes every cache and unregisters itself. The page also clears old registrations/caches once per UI version.

## Publishing a job for review
`python scripts/director_publish.py --job JOBID --create-releases` writes `docs/data/previews.json` (hashes, metadata, private watch link, no media) and
creates draft releases for each video and for the job bundle (storyboard, narration, captions) used by Regenerate. Commit and push the manifest.

## Local dashboard
`python dashboard/app.py` still serves the full studio with playable video, owner login, CSRF and one-time intents (`pipeline/preview_auth.py`, `pipeline/preview_publish.py`).
`scripts/preview_sandbox.py` runs everything on isolated data with a simulated upload.

## Setup checklist
- Secrets `YOUTUBE_TOKEN`, `YOUTUBE_CLIENT_SECRET`, `YOUTUBE_CHANNEL_ID` (exist).
- Repository variable `DIRECTOR_RIGHTS_EVIDENCE` (owner's rights attestation).
- Authorize each device once on `authorize.html`.
- The regenerate workflow installs ffmpeg, node and the stickman renderer on the runner; realistic footage needs network access to Wikimedia.

## Not covered by tests
Real dispatches, draft-release download inside Actions, the real renders and the YouTube upload run only on GitHub; the code paths are covered with simulated uploads, fake directors,
a mocked GitHub API in a real browser, and workflow-shape tests.
