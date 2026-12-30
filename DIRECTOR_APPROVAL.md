# Director preview approval and upload

Two stickman / realistic-footage previews of one storyboard are approved or rejected **independently**. Only a fresh,
explicit **Approve & Upload** for one exact preview (job id + director + video SHA-256) can reach YouTube.

## On GitHub Pages only (no server, tunnel or domain)
1. Owner renders a job locally, then `python scripts/director_publish.py --job JOBID --create-releases`.
   - Writes `docs/data/previews.json`: hashes, title, description, tags, rights credits. **No media, no secrets.**
   - Stores each video as a **draft** GitHub release asset (`preview-<job>-<director>-<sha12>`), visible only to people with
     write access to the repo. Commit and push `docs/data/previews.json`; Pages redeploys.
2. Owner opens the Pages **Previews** tab. Each version has a "Watch on GitHub (sign-in required)" link, its metadata and hash.
3. **Approve & Upload** (needs commercial-use confirmation, a rights reference and typing the hash prefix) or **Reject** sends
   one `workflow_dispatch` to `.github/workflows/director-review.yml` for that director only:
   - with a fine-grained token kept in the browser tab (`sessionStorage`, sent only to `api.github.com`), or
   - without a token, the page opens the workflow form in GitHub with the values copied (GitHub's own login is the credential).
4. The workflow runs only from `main`, only for the repository owner, serialised with the other state-changing workflows
   (`yasgu-state`). It: checks the manifest hash is still the published one, downloads the draft asset and re-hashes it, checks rights,
   kill switch (`data/kill_switch.json`) and the daily budget, refuses any preview that already has a queue item, creates the
   approved queue item, persists the reservation by **committing before upload**, then calls `upload.upload_approved`
   (which re-checks the hash and `_check_series_rights`). Outcomes: `uploaded`, `uncertain` (locked, link the existing id with
   `upload-approved.yml` `link_youtube_id`), or back to `awaiting_review` after a failure before YouTube received anything.
5. `docs/data/previews.json` is updated by the workflow; Pages redeploys through `deploy-pages.yml`.

Queue items created from a preview carry a `preview_binding`; `pipeline/upload.py` refuses them from any other path
(`upload-approved.yml`, dashboard, MCP) unless the matching approval id is passed.

## Local dashboard (optional, same code path as tests)
`python dashboard/app.py` shows the Previews tab with playable video and the same per-director Approve & Upload/Reject/Regenerate,
protected by the owner login, CSRF and one-time intents (`pipeline/preview_auth.py`, `pipeline/preview_publish.py`).
`dashboard/preview_server.py` is an optional minimal backend if a tunnel is ever added. `scripts/preview_sandbox.py` runs everything
on isolated data with a simulated upload.

## Owner setup
- Repository secrets `YOUTUBE_TOKEN`, `YOUTUBE_CLIENT_SECRET` (already present) and variable `YOUTUBE_CHANNEL_ID` (recommended).
- Optional: a fine-grained personal access token for this repository only, permission **Actions: Read and write**, nothing else.
- Merge this PR so `director-review.yml` exists on `main` (workflow_dispatch needs it there).
- Local: `YASGU_OWNER_TOKEN` in `.env` only if you use the local dashboard login.

## Limits
- Reviewing the video requires GitHub sign-in (draft release); Pages itself never serves video.
- Draft-release download and `workflow_dispatch` run only on GitHub, so they are covered by tests with simulated uploads and a
  workflow-shape test, not by a live run.
- `previews.json` titles and descriptions are public once pushed.
