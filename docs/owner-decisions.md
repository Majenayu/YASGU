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
