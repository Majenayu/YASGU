# Owner decisions (plan.md section 15)

These are the choices the agents made so the build could continue. Each one is the plan's recommended default
where it gives one, otherwise the most conservative option. Change any of them by editing the file named in
"Where it is set" and opening a PR.

| # | Decision | Chosen default | Why | Where it is set |
|---|---|---|---|---|
| 1 | Languages for the next month | **English only** (`en`); the Hindi path is built and tested but off | Hindi Kokoro voices are graded C and Edge Hindi word counts are unverified (T-11) | `brains.json` `director.languages` |
| 2 | Keep the `#Shorts` title suffix | **Yes**, keep it (current behaviour) | No change to existing uploads | `brains.json` `packaging.shorts_suffix` |
| 3 | Notification channel | **ntfy**, only when `NTFY_TOPIC` is set; otherwise nothing is sent | Free, no account needed; Telegram also supported | GitHub secret `NTFY_TOPIC` (or `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID`) |
| 4 | Kids niche (Made-for-Kids rules) | **Dropped from the director pipeline**; `made_for_kids` stays `false` | Avoids Made-for-Kids obligations until the owner decides | `brains.json` `strategist.niches` |
| 5 | Buy the one-time 10 USD OpenRouter credit | **No** (no money is spent) | Free 50 requests/day is enough with Groq and Gemini first | owner action only |
| 6 | Channel voice | **en-US-GuyNeural** (current voice) until the audition (T-09) is listened to | Keeps the channel sound unchanged | `data/voices.json` |
| 7 | Synthetic-media disclosure | **Description line on every video**: "Narration is computer-generated. Visuals are original animation or licensed footage." The API `containsSyntheticMedia` flag is **not** set yet | The current API field and policy wording were not verified here; a plain description line is always allowed | `pipeline/brains/packaging.py` `DISCLOSURE` |

Also chosen while building:
- LLM model names are **not** filled in (`brains.json` `models` is empty) because free model lists change. Until the owner
  adds them, every LLM agent is skipped as `unavailable` and the deterministic fallbacks run (rule director, template
  title, topic bank). Run `python scripts/healthcheck.py --list-models` (or the Healthcheck workflow) to see what is available.
- Loudness target **-14 LUFS**, true peak **-1.5 dBTP** (plan's starting values, marked unverified).
- Thumbnail OCR check uses **pytesseract** when installed; if it is missing the legibility check falls back to text-size
  and contrast rules and records `ocr: unavailable`.
- Footage providers: Commons, then Pixabay (rules verified), then Pexels. **Pexels stays off** (`visuals.pexels_license_verified: false`) because its docs and licence page returned 403 to our checks; the owner turns it on after reading https://www.pexels.com/license/. Both need their API key secret.
- A scene with no licensed clip becomes an original stickman card (`visuals.scene_card: true`), labelled `original_motion_graphic` in the credits.
- Thumbnails (T-15): fonts are bundled under `assets/fonts/` with their OFL licence files (Anton for English, Noto Sans
  Devanagari Bold for Hindi); the brand kit is `assets/brand/kit.json`. `rembg` subject cut-outs are **not** used yet
  (model weight licences unverified); the subject is shown as a framed panel instead. Frames come from the finished
  video, so burned-in captions can appear in the subject panel. Hindi text is drawn without complex shaping unless
  Pillow has libraqm, so some conjuncts may look wrong; Hindi is off anyway (decision 1). YouTube may require a
  verified channel for custom thumbnails; a refused `thumbnails.set` never fails the upload.
- Critic (T-17): a `needs_attention` verdict is **shown on the card but does not block** the owner's Approve; the
  owner can still watch and decide. Only realistic-footage visuals (new clip choice) and thumbnails are re-run
  automatically (at most 2 times each); a stickman re-render would be identical, so it goes straight to the owner.
  Loudness window for the finished video: -18 to -10 LUFS.
- Packaging (T-16): titles at most 60 characters before the ` #Shorts` suffix; at most 3 hashtags (`#Shorts`,
  the niche, `#awesomecontents`); the description lists the brief's sources and the disclosure line.
- Regenerate menu (T-18): **Visuals** re-renders one director (`director-regenerate.yml`, unchanged). **New voice**,
  **New script** and **New topic** start a new job through `director-make.yml` (`mode: new_take` with `take: voice`
  or `take: script`, or `mode: new_video`), because that workflow already has the LLM secrets and the long-build
  concurrency group. A take reuses the parent's brain artifacts from its private job bundle (`brains__*.json`). The
  old video stays on the screen until a decision is made.
- Operations (P4): notifications go to ntfy, then Telegram, and only when their secrets exist (a new video is ready, a
  job needs attention, an upload finished or is uncertain, the health check failed). The daily health check
  (`healthcheck.yml`) commits `data/health.json` and a public summary `docs/data/health.json` (service names and
  ok/down/off only) that feeds the System strip on Pages, and the run fails (red) when a provider with a key, Edge-TTS
  or Commons is down. Weekly housekeeping (`housekeeping.yml`) is a **dry run** until the owner sets repository
  variable `HOUSEKEEPING_APPLY=true` (or dispatches it with apply). It only deletes DRAFT releases of rejected or
  superseded previews and bundles of finished jobs older than 14 days, cache older than 7 days and logs older than 30.
- Memory (T-22): `data/memory/videos.json` records each uploaded video's style choices (hook, title, thumbnail layout) and its views at 48 h and 7 d (from `sync-views`). The style bandit explores at random (epsilon 0.2 after that) until 20 videos have views; the top 5 hooks and titles are shown to the Writer and Packaging prompts as examples. YouTube Analytics retention is not used (it needs extra OAuth scopes).
