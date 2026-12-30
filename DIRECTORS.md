# Directors (local previews)

Two opt-in directors render one shared, versioned storyboard (`pipeline/directors/storyboard.py`, version 1):
narration, word timings, caption timeline and scene plan. Both previews use the same narration audio and the
same caption file. No music. Existing daily pipeline defaults are unchanged.

- `stickman`: original Node Canvas animation (`directors/stickman/`). Run `npm install` there once (project-local, `@napi-rs/canvas` only).
- `realistic_footage`: Wikimedia Commons clips (CC0, public domain, CC BY). Each clip gets a source record in `footage_sources.json` and `credits.txt`. Clips are never reused in one job. A scene without a usable clip stops the render with `MissingFootageError`.

```
python -m venv .venv ; .venv\Scripts\pip install -r requirements.txt
python scripts/director_preview.py --directors stickman realistic_footage
```

Preview jobs live in `output/previews/<job_id>/` and never touch `queue/queue.json`.
Approval (dashboard `/previews.html`, `POST /api/previews/<job>/<director>/approve`, MCP `approve_preview`) needs the
SHA-256 of the exact video and is invalid once the video or storyboard changes. `previews.approval_is_valid` is the
gate any future production step must call. Nothing here uploads, publishes or pushes.

Narration uses the existing Edge TTS module (free online service, `en-US-GuyNeural`); the Node project has no TTS dependency.
