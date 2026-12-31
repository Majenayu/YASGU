# YASGU — awesomecontents Shorts automation

One realistic YouTube Short per day. Quality before quantity.
Channel: **awesomecontents**. Language + voice: Hindi/English, male/female, random each day from `config.json`.
Nothing uploads without Majen's approval. Upload is **PUBLIC** after approval, through the official YouTube Data API.

This repo runs on **GitHub only** (free): GitHub Actions builds the video, GitHub Releases stores it,
GitHub Pages hosts the dashboard. No laptop is needed after setup.

---

## How it works (director pipeline, plan.md)

```
Pages "New video" (or the optional daily schedule)   director-make.yml  (no upload)
  brains: Strategist -> Writer -> Planner -> Voice -> two directors (stickman, realistic footage)
          -> Thumbnail -> Packaging -> Critic (automatic quality check, reroutes)
  private draft Releases + docs/data/previews.json (hashes and metadata only)

Majen reviews each version on the Pages director screen (inline private player)
  Approve & upload / Reject / Regenerate (visuals, voice, script, topic) / pick a thumbnail
  Approve -> director-review.yml: exact-sha check, rights, kill switch, budget, duplicate guard -> YouTube upload

Daily: healthcheck.yml (System strip), sync-views.yml (views feed the Memory brain). Weekly: housekeeping.yml.
```

The old daily pipeline (daily-render.yml, queue-action.yml, the stock/script/captions/produce modules and the MCP
tools) was retired (plan.md section 13). The shared upload, queue, duplicate and link-recovery code is kept:
`upload-approved.yml` still handles legacy queue items and `link_youtube_id`.

Hard rules built in:

- **No upload in `director-make.yml`.** Upload only happens in `director-review.yml` (or `upload-approved.yml` for legacy items) after a fresh approval.
- **Duplicate guard.** An item with a `youtube_video_id`, or status `uploaded_private` / `needs_link_check`, is never uploaded again.
- **Timeout recovery.** If the upload reply is lost after YouTube may have received the video, the item becomes
  `needs_link_check`. Do **not** upload again. Link the existing YouTube video id instead (see below).
- **Daily limit.** 5 hours hard stop (`daily_run_limit_hours` in `config.json`). Budget is stored in `data/budget.json`
  and shown in the dashboard.
- **Kill switch.** `data/kill_switch.json` (or the dashboard STOP ALL). When on, nothing renders or uploads.
- **Secrets only in GitHub Secrets / local `.env`.** Never in code, chat, logs or commits. `.gitignore` blocks
  `.env`, `client_secret.json`, `data/youtube_token.json`, `*.mp4`, `output/`, `logs/`.

---

## Repository structure

```
.github/workflows/        director-*.yml, healthcheck.yml, housekeeping.yml, upload-approved.yml, sync-views.yml, deploy-pages.yml
config.json               channel, languages, voices, niches, video rules, sources, upload mode
pipeline/                 core code: brains/ (the director brains), directors/, previews, preview_*, director_remote,
                          config, voice, render, quality, thumbnail, metadata, queue, budget, upload, runlog, topic_rules
scripts/                  entrypoints: director_*.py, healthcheck.py, housekeeping.py, upload_approved.py, sync_views.py,
                          export_dashboard_data.py, setup_youtube_secrets.py, get_youtube_token.py
dashboard/app.py          local FastAPI monitor (http://127.0.0.1:8765)
docs/                     static PWA dashboard for GitHub Pages (reads docs/data/) + docs/data/
queue/queue.json          approval queue (status, metadata, ids, views, youtube_video_id)
data/                     views.json, used_topics.json, budget.json, kill_switch.json
tests/                    pytest tests (always use temp files, never the real queue)
```

Queue status values: `pending_approval`, `approved`, `rejected`, `needs_regenerate`, `needs_link_check`, `uploaded_private`.

---

## GitHub setup — exact steps for Majen

### 1. Push this folder to a new GitHub repository

The repo must be **public** (GitHub Pages and public release assets work free on public repos).
Run locally in `E:\N8N\Youtube\YASGU`:

```bash
git add -A
git status --short          # check: .env, client_secret.json, data/youtube_token.json, *.mp4 must NOT be listed
git commit -m "YASGU cloud pack: workflows, PWA dashboard, pipeline"
git branch -M main
git remote add origin https://github.com/<YOUR-NAME>/<REPO>.git
git push -u origin main
```

If git asks for a password, use a GitHub Personal Access Token as the password (Majen only, never share it).

### 2. Add GitHub Secrets

Repository -> **Settings -> Secrets and variables -> Actions -> New repository secret**.
Add only the names below. Never paste a secret in chat, code or an issue.

| Secret name | Required | What it is |
|---|---|---|
| `PEXELS_API_KEY` | yes (stock) | Pexels API key (free account) |
| `PIXABAY_API_KEY` | yes (stock) | Pixabay API key (free account) |
| `OPENROUTER_API_KEY` | optional | For fresh daily scripts. Without it the built-in script bank is used. |
| `YOUTUBE_TOKEN` | yes (upload + views) | Full JSON text of `data/youtube_token.json` |
| `YOUTUBE_CLIENT_SECRET` | yes | Full JSON text of `client_secret.json` |

Optional repository **variable** (Settings -> Secrets and variables -> Actions -> Variables): `OPENROUTER_MODEL`
(default `openrouter/free`).

### 3. Make your YouTube token (one time, on your computer)

1. Google Cloud Console -> create/select a project -> **Enable YouTube Data API v3**.
2. OAuth consent screen -> External -> add your Google account as a test user.
3. Credentials -> Create credentials -> OAuth client ID -> **Desktop app** -> download JSON -> save as
   `client_secret.json` in this folder.
4. Run locally: `python scripts/get_youtube_token.py` and sign in with the account that owns **awesomecontents**.
   Approve access. The script saves `data/youtube_token.json` (gitignored).
5. Copy the **full text** of `data/youtube_token.json` into the GitHub secret `YOUTUBE_TOKEN`.
6. Copy the **full text** of `client_secret.json` into the GitHub secret `YOUTUBE_CLIENT_SECRET`.

### 4. Turn on GitHub Pages

Repository -> **Settings -> Pages -> Build and deployment -> Source: GitHub Actions**.
The `deploy-pages.yml` workflow publishes `docs/`. The URL appears in Actions -> Deploy Dashboard
(usually `https://<YOUR-NAME>.github.io/<REPO>/`).

### 5. Link the first video (DO NOT upload it again)

The first video "Win Your First Hour" (`3dac7a57`) was already uploaded to YouTube, but the reply timed out,
so its `youtube_video_id` is empty. It is marked `needs_link_check` and the upload guard blocks it.

1. Open YouTube Studio -> find the video -> copy the video id or link.
2. GitHub -> **Actions -> Upload Approved Short (public) -> Run workflow**:
   - `item_id`: `3dac7a57`
   - `link_youtube_id`: paste the id or full link (for example `https://youtu.be/XXXXXXXXXXX`)
3. Run. No upload happens. The job only links the id, sets status `uploaded_private`, and updates the dashboard.
   The next `Sync YouTube Views` run will start showing its views.

### 6. First test run of the director pipeline

On the Pages director screen tap **+ New video** (or GitHub -> **Actions -> Director make (new video for review) -> Run workflow**).
Wait for the green check. Then check:

- **Pages**: two new cards (Stickman, Realistic footage) with an inline private player, thumbnail picker and "Why this video".
- **Releases**: private draft releases `preview-<job>-<director>-<sha12>` and the job bundle `job-<job>`.
- No upload happened.

### 7. Review and upload

1. Open the dashboard -> Review the video. If it is good, **Approve**. If not, **Reject** or **Regenerate**.
2. GitHub -> **Actions -> Upload Approved Short (public) -> Run workflow** -> `item_id` = the approved item id.
3. The workflow uploads public, sets title/description/tags/thumbnail, saves `youtube_video_id`, and commits the queue.

### 8. Daily automatic runs

Already scheduled:
- `daily-render.yml` was retired; `director-make.yml` runs daily only when repository variable `DIRECTOR_DAILY=true`
- `sync-views.yml` — 04:15 UTC (09:45 IST) every day

Rotate/choose niches: edit the weekly schedule in `pipeline/topic_rules.py` (`WEEKLY`) or dispatch `director-make`
manually with a `niche` input. Language and voice are picked random per day by `config.json`.

---

## Local development (optional)

```bash
python -m pip install -r requirements.txt
copy .env.example .env        # add your local keys, never commit .env
python dashboard/app.py       # http://127.0.0.1:8765
python -m pytest tests -q     # tests use temp queue/data; real queue is never touched
python scripts/director_make.py make                  # local build of a new job, no upload
```

FFmpeg: installed automatically in Actions; locally the code finds the Freebuff runtime FFmpeg or PATH
(`FFMPEG_BIN` in `.env` overrides).

---

## Dashboard data (`docs/data/`)

The static dashboard reads only files in `docs/data/`:
`queue.json`, `budget.json`, `niches.json`, `config.json`, `meta.json`.
They are written by `scripts/export_dashboard_data.py` (called by workflows).
Local laptop paths and secrets are never exported.

## Release assets

Each daily item gets a GitHub Release tagged `video-<item_id>` with `final.mp4`, `thumbnail.jpg`, `script.txt`,
`metadata.json`. The public URLs are saved in the queue item (`video_url`, `thumbnail_url`) and used by the
dashboard preview and by the upload workflow (it downloads the video from the release when no local file exists).

## Troubleshooting

| Problem | What to do |
|---|---|
| `PEXELS_API_KEY is not set` / `PIXABAY_API_KEY is not set` | Add the secret. Coverr and Mixkit still work without keys. |
| Script is repeated / built-in bank used | Add `OPENROUTER_API_KEY` secret. Used topics are stored in `data/used_topics.json`. |
| `needs_link_check` | Do NOT upload again. Find the video on YouTube Studio and run `Upload Approved Short` with `link_youtube_id`. |
| `YOUTUBE_TOKEN secret is missing or invalid` | Re-run `python scripts/get_youtube_token.py` locally, copy the JSON into the secret. |
| Upload refused: only approved items | Approve the item in the dashboard first (status must be `approved`). |
| Daily run skipped: target reached | Expected: 1 video/day. Manual run with `force=true` for an extra video. |
| Kill switch ON | Set `data/kill_switch.json` to `{"on": false}` (or use dashboard Resume) and commit. |
| Edge-TTS network error | The pipeline retries; run the workflow again. |
| Old YASGU files (`src/`, `config/`, `assets/docs`) | Legacy upstream code, unused by the cloud pipeline and ignored by `.gitignore`. Delete them from the repo when convenient. |


## GitHub operation
- Use standard hosted Linux runners in a public repository for free compute. A public repository and Pages site make preview assets and queue content accessible to others; never store confidential content or secrets in them. YouTube upload still requires approval.
- Configure Pexels and/or Pixabay free API keys. Cloud rendering uses these documented free APIs, or Wikimedia Commons (explicit public-domain/CC0 video metadata only), and a free script model or built-in scripts. A suitable free stock key is recommended for reliable daily variety.
- Pages has no server or write token; the buttons open authenticated GitHub workflows. Cloud Control stops or resumes future work; cancel a currently running job in Actions if needed.
- An upload reservation is pushed before the YouTube request. Never repeat an interrupted reserved upload without checking YouTube Studio and linking the existing video.
- The original upstream remote must not be pushed to. Use a repository you own, configure Pages to deploy with Actions, and add the required GitHub Secrets privately.

- Set the optional repository variable YOUTUBE_CHANNEL_ID to the exact intended YouTube channel ID. Before reserving an upload, YASGU checks the authenticated channel. The approve_reviewed checkbox authorizes a reviewed preview in one GitHub workflow run.
- Regeneration reuses the same script and stock scene queries when stored, creates a fresh preview, and archives the prior item only after successful publication. Legacy items without scene queries get a fresh same-niche script.
- The dashboard has a copyable workflow form guide and automatically refreshes cloud state without requiring your laptop.

Wikimedia Commons is a keyless fallback. It records creator, license and original source links; landscape fallback is accepted only at 4K-height crop-safe resolution. If suitable footage cannot be found the render fails safely, rather than using unlicensed footage. Review source rights and composition before approving any upload.

## Credits and connection check
Based on the GPL-3.0 licensed upstream [hankerspace/YASGU](https://github.com/hankerspace/YASGU). The Verify YouTube Connection workflow checks the authenticated channel without uploading. Start it once after connecting encrypted repository secrets.
