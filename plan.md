# YASGU Director Pipeline: build specification (v2)

Audience: coding agents that will build this, and the owner who approves it.
Scope: **director pipeline only** (stickman + realistic_footage previews, the Pages review UI, approve/upload). The old daily pipeline is retired (section 13).
Status: specification only. Shipped so far: mobile Pages UI (commit `ed7fd31`). No pipeline code has changed.

---

## 0. How an agent must use this document

1. Read section 2 (verified contracts) before touching code. Everything there was read in this repo. Do not "improve" those contracts without a task that says so.
2. Tags: **[V]** = verified (in this repo or on the vendor's page, during this research). **[U]** = unverified; the task that depends on it starts with a "look up" step. Never build on an [U] claim without doing that step and writing the result in the task's PR description.
3. Work in the order of section 12. Each task lists files, depends-on, and a **Definition of Done (DoD)** that is a test or a command. A task is not done until its DoD passes and `python -m pytest -q` is green (38 director tests pass today [V]).
4. Invariants (section 1.3) override everything else, including a faster design.
5. No network in unit tests. Fakes are injected the same way the repo already does it: `tts=`, `search=`, `fetch=` parameters [V: `previews.create_job`].
6. Secrets are read with `config.env(NAME)`. Never print, log, commit, or put them in workflow `run:` text [V: `scripts/check_secrets.py` runs in CI].
7. If a task is ambiguous, stop and add the question to section 15 instead of guessing.

---

## 1. Goal, scope, invariants

### 1.1 Goal
One high-quality Short per day (more later), made entirely on GitHub (Actions + Pages + Releases), from "what should we make" to "ready for the owner's Approve tap". The result must **sound and look made by a person**, not by a script: natural voice, a script written for the ear, and a thumbnail with one clear idea.

### 1.2 Scope
In: topic selection, script, storyboard, voice, stickman render, realistic footage render, thumbnail, title/description, automatic QA, publish to review, Pages UI, approve/reject/regenerate, upload through the existing safeguards.
Out: the daily queue pipeline, the old local "studio" dashboard, music, voice cloning, multi-platform posting.

### 1.3 Invariants (never break; each already has tests [V])
- I1. Nothing uploads without a fresh owner Approve for the exact `(job_id, director, sha256)`.
- I2. Duplicate guard, `needs_link_check`, kill switch, 5-hour budget, narration-rights attestation stay as they are (`pipeline/director_remote.py`, `pipeline/upload.py`, `pipeline/budget.py`).
- I3. A footage clip with missing license, title or page URL blocks upload (`director_remote.prepare_upload`).
- I4. `docs/data/previews.json` is public. It may hold hashes and metadata only: no keys, no rights evidence, no preview bindings (`public_manifest_check`).
- I5. Videos are never public before approval: draft Release assets plus encrypted `docs/media/<sha>.bin`.
- I6. Storyboard v1 jobs keep rendering and validating (old jobs and tests).
- I7. Every external call has a timeout, a retry budget and a fallback. No agent may loop forever.

---

## 2. Verified contracts in the current code [V]

### 2.1 Job and storyboard
- Job folder: `output/previews/<job_id>/` with `job.json`, `storyboard.json`, `narration.mp3`, `narration.words.json`, `captions.ass`, `<director>/preview.mp4`, `footage_sources.json`, `credits.txt`. In Actions the folder is rebuilt from the draft Release `job-<job_id>` (`director_remote.download_bundle`).
- `previews.create_job(story_slug, directors, tts, cache_dir, search, fetch, job_id)` reads a **story dict** from `pipeline/directors/stories.STORIES`. Today there is exactly one story: `why-your-brain-loves-procrastination`.
- Story dict contract (this is the integration point for the new brains):
```
{ "slug": str, "topic": str, "voice": str (must be in config.json voices),
  "target_seconds": float,
  "segments": [ { "id": "s1", "text": str,
                  "stickman": { "setting": "desk", "template": str, "cues": [ {"id": str, "on": <word in this segment>} ] },
                  "footage":  { "queries": [str], "keywords": [str], "exclude": [str], "start": float|None } } ] }
```
  plus a module-level `CHARACTERS` list (Mia, Bram).
- `timeline.build_storyboard` synthesizes once (twice if rate must change), then **requires the voice engine to return exactly one timed word per whitespace token of the script** with matching normalized text (`align_segments` raises otherwise).
- Speech must end inside `SPEECH_END_RANGE = (17.8, 19.7)` for a 20 s video; the target is hard-coded to 19.0 s. `previews.verify_video` requires 1080x1920, an audio stream, and duration within 0.15 s of the storyboard.
- `storyboard.validate`: version must be `1`, scenes contiguous and covering the duration, captions ordered, **music must be empty**. `render.js` also rejects any version other than 1.
- Caption cues: max 3 words and 18 characters each; ASS file shared by both directors.
- `voice.make_voice` only accepts voices listed in `config.json` `voices`; it uses Edge-TTS `WordBoundary` events and retries 3 times.

### 2.2 Directors
- Stickman (`directors/stickman/`): Node + `@napi-rs/canvas`. Templates are functions in `scenes.js` exported as `{hook, task, scroll, loop, start}`; they are **specific to the procrastination story** (a desk, a laptop, a sticky note that says LATER, a phone). `render.js` picks `scenes[scene.stickman.template]`; it builds `S = {ctx, W, H, T, t, start, scene, since(id), cueT(id)}`; there is a `--frames <dir> t1,t2` mode that writes PNGs. Characters: Mia (stickman rig with named poses in `rig.js`) and Bram (a brain). Slow zoom per scene and a white flash at scene cuts.
- Realistic (`pipeline/directors/realistic.py`): sources only **Wikimedia Commons**; accepts public domain, CC0 and CC BY 2.0 to 4.0; minimum height 1080; minimum clip length 3 s; one clip per scene; hard cuts; raises `MissingFootageError` if any scene has no licensed match; polite pacing of 1 request per second.
- Both directors compose with the same narration, captions and watermark (`timeline.compose`).

### 2.3 Review and upload
- `scripts/director_publish.py` creates draft Releases and writes `docs/data/previews.json`. It is documented as "run locally by the owner". **It is the reason nothing can be created from the web today.**
- `director-regenerate.yml` re-renders one director from the stored bundle (same narration, same storyboard). `director-review.yml` approves/rejects. Both use `concurrency: yasgu-state`, which serializes all state-changing runs.
- Metadata is templated: `metadata.build_metadata(topic, "facts", script, "en")` gives title `"<topic> #Shorts"`, description = first 1200 characters of the script + hashtags, language fixed to `"en"`.
- `pipeline/thumbnail.py` exists (frame grab + big text + watermark, 1080x1920 JPG) but **the director path never calls it**. `upload.py` can set a thumbnail from `thumbnail_path` and treats failure as non-fatal.
- Encrypted media for the Pages player: format `YPV1` + AES-GCM, key in repository variable `DIRECTOR_MEDIA_KEY`, built by `scripts/build_preview_media.py` and the Pages deploy.
- GitHub Actions secrets present: `YOUTUBE_CHANNEL_ID`, `YOUTUBE_CLIENT_SECRET`, `YOUTUBE_TOKEN`, `DIRECTOR_MEDIA_KEY`, `DIRECTOR_RIGHTS_EVIDENCE`. No LLM or stock keys.
- Repository is public (Actions on standard runners are free) [V: GitHub billing docs].

---

## 3. Gaps to close (why this is not "next level" yet)

| # | Gap | Evidence |
|---|---|---|
| G1 | No new topics: one hard-coded story; Regenerate only re-renders it. | `stories.STORIES` |
| G2 | Nothing creates a job from the web. | `director_publish.py` is local |
| G3 | Voice is one Edge-TTS call over the whole script at a single speed: no phrasing, no pauses, no performance. | `voice._synthesize`, `timeline.synthesize_narration` |
| G4 | Script is whatever the story file says; no writing for the ear, no fact check. | `stories.py` |
| G5 | Stickman templates only tell one story. | `scenes.js` |
| G6 | Realistic director has a single source and fails the whole job if one scene lacks footage. | `realistic.select_footage` |
| G7 | No thumbnail in the director flow. | grep: no caller |
| G8 | Title, description, tags are templated and English-only. | `metadata.build_metadata` |
| G9 | No automatic quality judge beyond resolution/audio/duration. | `previews.verify_video` |
| G10 | Long generation would block Approve taps (same concurrency group). | workflow files |
| G11 | One provider and no fallbacks anywhere. | `script.py` (OpenRouter only) |

---

## 4. Target architecture: brains, slots, agents

Vocabulary (use these words exactly):
- **Brain**: a stage of the pipeline with one job (for example Voice). Has an input artifact, an output artifact and a quality gate.
- **Slot**: one step inside a brain (for example "synthesis"). A slot has an **ordered list of agents**. The first agent that returns a valid result wins; the others are fallbacks.
- **Agent**: one concrete implementation (a provider, a model, a deterministic algorithm). An agent either returns data that passes the slot's validator, or raises `AgentError`.
- **Artifact**: a JSON file in `output/previews/<job_id>/brains/<brain>.json`. A brain whose artifact exists and validates is skipped on re-run (resume).

```
Memory brain (what worked) ------------------------------------------+
                                                                      v
Strategist -> Writer -> Planner -> Voice -> Visuals -> Thumbnail -> Packaging -> Critic -> Publish -> notify
 (topic)     (script)   (story)    (audio)  (2 videos)  (images)    (meta)       (judge)   (Release+manifest)
    ^                                                                               |
    +---------------- Critic can send a job back to ONE brain with a reason (max 2x) +
```

### 4.1 Fallback semantics (four levels, in order)
1. **Retry same agent** for `transient` errors (HTTP 429/5xx, timeout): max 2 retries, backoff 2 s then 6 s, honor `Retry-After`.
2. **Repair**: for `invalid_output` (JSON/schema/validator failure) re-ask once with the validator's error text, then fall to the next agent.
3. **Next agent in the slot** (different provider or algorithm).
4. **Degrade or stop**: a slot is `required` or `optional`. If every agent fails, an optional slot is skipped and the job gets flag `degraded:<slot>`; a required slot ends the job as `needs_attention` with the reason shown on the Pages card. **Never fail silently.**

Hard rules:
- A job uses **one voice engine for the whole video**. If it fails halfway, restart synthesis with the next engine; never mix voices in one video.
- The Critic's Judge agents must use a **different provider than the one that wrote** the artifact when more than one is available (reduces self-approval).
- `unavailable` (no key, quota used up) is not an error: the agent is skipped and noted in the trace.

### 4.2 Trace
Every agent attempt appends to `job.json` `trace[]`:
`{brain, slot, agent, provider, model, status: ok|skipped|transient|invalid|fatal, ms, tokens_in, tokens_out, note}`.
A short public-safe summary goes into the manifest entry (`trace_summary`: agent names and degraded flags only) and shows on the card under "How this was made".

---

## 5. Shared runtime (`pipeline/brains/`)

New package. Files and responsibilities:

| File | Responsibility |
|---|---|
| `core.py` | `JobContext`, `Agent`, `Slot`, `Brain`, `AgentError(kind, message, retry_after=None)`, `run_slot()`, trace writer, resume logic |
| `config.py` | loads `brains.json` (chains, thresholds); validates agent names exist |
| `llm.py` | `LLMRouter.complete(task, messages, schema, temperature)`; providers below; JSON-mode + schema validation + repair |
| `state.py` | `data/provider_state.json`: per-provider requests today, last 429 time, cooldown until; atomic write |
| `schemas.py` | JSON-schema dicts + `validate(name, obj)` for every artifact in section 6 |
| `strategist.py`, `writer.py`, `planner.py`, `voice.py`, `visuals.py`, `thumbnail.py`, `packaging.py`, `critic.py`, `memory.py` | one brain each |
| `orchestrator.py` | runs brains in order, handles Critic reroutes, writes `job.json` |
| `lint.py` | deterministic text linters (section 6.2) |

Do not rename or move `pipeline/voice.py` and `pipeline/thumbnail.py`; the new brains wrap them.

### 5.1 `brains.json` (single place to change fallback order)
```json
{
  "limits": {"job_minutes": 45, "llm_calls_per_job": 60, "critic_reroutes_per_brain": 2},
  "slots": {
    "strategist.candidates": {"required": true,  "agents": ["wikipedia_feed", "hackernews", "llm_brainstorm", "own_analytics"], "mode": "collect"},
    "strategist.select":     {"required": true,  "agents": ["llm_editor", "rubric_scorer", "topic_bank"]},
    "writer.draft":          {"required": true,  "agents": ["llm_scriptwriter"]},
    "voice.synthesis":       {"required": true,  "agents": ["edge_tts", "kokoro", "indic_parler"]},
    "voice.alignment":       {"required": true,  "agents": ["engine_native", "faster_whisper"]},
    "thumbnail.concept":     {"required": false, "agents": ["llm_concept", "rule_concept"]}
  }
}
```
`mode`: `first_success` (default) or `collect` (run all, merge results). The agent list for every slot is in section 6; the file above is only the shape.

### 5.2 LLM router
- Chain (default): **Groq -> Gemini -> OpenRouter `:free` -> Cloudflare Workers AI**. Order lives in `brains.json`, not in code.
- Secrets: `GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, `CF_ACCOUNT_ID`, `CF_API_TOKEN`.
- **Do not hard-code model names.** Each provider reads its model from an env var or `brains.json` (`models.<provider>.<task>`), because free model lists change. `healthcheck.yml` lists available models and fails loudly if a configured one disappeared.
- Task profiles: `creative` (temperature 0.8), `strict_json` (0.2), `judge` (0.0).
- Output: always ask for JSON; always validate against `schemas.py`; on failure repair once (4.1).
- Quota awareness (all [V] unless noted):
  - OpenRouter `:free` models: 20 requests/min; 50/day if less than $10 of credit was ever bought, 1000/day if at least $10 (granted from 9 credits). `GET /api/v1/key` returns `free_model_daily_requests`; call it before long jobs.
  - Gemini: limits are per project, daily quota resets at midnight Pacific; read your numbers in AI Studio. Free tier has **no** image generation model.
  - Cloudflare Workers AI: 10,000 Neurons/day free; neuron prices differ per model (listed on the pricing page).
  - Groq: free tier exists, limits per model **[U]**: look up in the Groq console before relying on it.
- `state.py` records a cooldown when a provider returns 429 and skips it until then.
- Provider API shapes (endpoint paths, JSON-mode flags) are **[U]** except OpenRouter's chat completions URL already used in this repo. First task (T-03) must read each vendor's current docs and record the exact request shape in a comment at the top of each provider class.

### 5.3 Determinism and caching
- Every LLM agent stores `{prompt_hash, provider, model, output}` in the artifact so a re-run can reproduce or diff.
- Seeds: all random choices (pause jitter, tie-breaks) use `random.Random(f"{job_id}:{brain}:{slot}")`.
- Network results (Wikipedia, Commons, stock) are cached in `output/cache/` keyed by URL hash; Actions cache action keeps it between runs [design].

### 5.4 Safety limits
- `limits.job_minutes` is enforced by the orchestrator; on timeout the job ends `needs_attention` and keeps completed artifacts.
- `pipeline.budget.session()` wraps the whole job (existing 5-hour daily limit and kill switch apply) [V].

---

## 6. Brain specifications

Every brain section has: purpose, input, output schema, slots/agents (in fallback order), rules, acceptance tests.
Schemas are given in a compact form; `schemas.py` implements them with `additionalProperties: false`.

### 6.1 Strategist (what to make)
Purpose: pick a topic that is new, interesting, checkable, and can be shown with the visuals we can legally get.

Output `brief.json`:
```json
{ "brief_id": "b-20261231-01", "niche": "facts", "language": "en",
  "topic": "string <= 70", "angle": "one sentence: the surprising point",
  "why_now": "string", "format": "explainer|myth_bust|story|list",
  "target_seconds": 30,
  "hooks": ["3 candidate opening lines"],
  "facts": [{"claim": "string", "source_url": "https://...", "source_title": "string", "quote": "<= 200 chars from the source"}],
  "visual_plan": {"realistic_feasible": true, "probe_hits": 7, "stickman_ok": true},
  "risk_flags": [] }
```
Slots:
1. `candidates` (mode `collect`, required): agents
   - `wikipedia_feed`: Wikimedia REST feed for the day (featured article, most read, "on this day"). **[U]** endpoint and response shape: verify at `api.wikimedia.org`/REST docs; send the repo's existing User-Agent (`UA` in `realistic.py`) as Wikimedia requires an identifying UA **[U: policy wording]**.
   - `hackernews`: Firebase API top stories (curiosity/tech) **[U]** verify endpoint.
   - `llm_brainstorm`: 15 ideas for the niche, each with a one-line surprising angle, constrained to topics that can be verified on Wikipedia.
   - `own_analytics`: top and bottom videos from `data/views.json` [V exists] to bias themes.
   - Not used: Reddit (blocks cloud IPs, rate rules) **[U]**; Google Trends RSS only as optional extra **[U]** (unofficial).
2. `dedupe` (deterministic, required): normalize (casefold, strip punctuation, drop stop-words), compare against `data/used_topics.json` **and** every topic in `docs/data/previews.json`; reject if token Jaccard >= 0.6 or the same Wikipedia page id. Writes the topic to used_topics only when the job is **published**, not when generated (so rejected jobs do not burn topics).
3. `select` (required): agents `llm_editor` (scores each candidate 1-5 on curiosity, visual-ability, checkability, evergreen, risk; returns the winner and reason) -> `rubric_scorer` (same rubric with deterministic heuristics: title contains number/contrast, Wikipedia page length, has images) -> `topic_bank` (`data/topic_bank.json`, 100+ owner-reviewed topics; last resort so a day is never empty).
4. `fact_seed` (required): fetch the winner's Wikipedia extract (REST summary) and store 3-6 `facts[]` with `quote` copied from the page. The Writer may only use claims backed here (6.2).
5. `footage_probe` (optional): run 3 Commons searches for the topic's main nouns using `realistic.search_commons` with a probe limit; set `visual_plan.realistic_feasible = hits >= 6` (threshold to tune). If false, the job is created with `directors=["stickman"]` only, and the card says so (fixes G6 for the realistic director without lying about it).

Acceptance tests (offline fakes): duplicate topic rejected; empty candidate list falls to `topic_bank`; `facts[].quote` must be a substring of the fetched extract; `llm_editor` returning invalid JSON triggers repair then `rubric_scorer`.

### 6.2 Writer (script for the ear)
Purpose: a short script that sounds like a person telling a friend something fascinating.

Output `script.json`:
```json
{ "language": "en", "title_working": "string",
  "beats": [ {"id": "b1", "role": "hook|setup|reveal|payoff|cta",
              "text": "spoken text, numbers spelled out, no symbols",
              "claims": [{"text": "string", "fact_index": 0}],
              "emotion": "curious|surprised|calm|warm|urgent",
              "pace": "slow|normal|fast", "pause_after_ms": 350} ],
  "word_count": 78, "est_seconds": 30, "lint": {"avg_sentence_words": 11.2, "banned_hits": []} }
```
Slots:
1. `hooks` (optional): `llm_hooksmith` writes 6 openings (<= 12 words, a concrete image or a question the viewer cares about, no "Did you know", no "In today's video"); `llm_judge` picks one. Fallback: first of `brief.hooks`.
2. `draft` (required): `llm_scriptwriter` with the Brief and the facts; structure hook (0-3 s) -> setup -> reveal -> payoff -> short soft CTA. Few-shot examples come from `memory` (best hooks of this channel) when available.
3. `fact_check` (required): `claim_mapper` (deterministic: every claim must reference a valid `fact_index`; claims without one are listed) then `llm_fact_judge` (different provider than the draft when possible) removes or rewrites unsupported claims. Source URLs are never produced by the LLM; they are copied from `brief.facts`.
4. `humanize` (required): `llm_humanizer` rewrites for speech; then **deterministic lint must pass** (`lint.py`):
   - average sentence length 8-14 words; no sentence over 22 words; at least one sentence of 5 words or less;
   - contractions used where natural ("it's", "you're") for English;
   - direct address ("you") at least twice; concrete nouns over abstractions;
   - banned phrases (starter list, extend freely): "delve", "tapestry", "in conclusion", "it is important to note", "in today's video", "did you know", "unlock", "game-changer", "let's dive in";
   - no three consecutive sentences starting with the same word;
   - numbers spelled out, no digits, `%`, `&`, `$`, emoji, parentheses, or abbreviations that a voice may spell wrongly (use `lint.normalize_for_tts()` and `data/pronunciations.json` for respellings, for example "GIF" -> "jiff").
   Reason: the storyboard requires one voice word per script token [V]; symbols and digits break that count.
5. `fit` (required): `length_fitter` trims or asks the LLM to expand to `target_seconds * words_per_second` where words/second comes from the chosen voice's measured rate (start with 2.6 for English **[U: measure]**; store measurements in `data/voice_stats.json`).
Hindi: the Writer outputs Devanagari. Tokenization is whitespace; **[U]** verify that Edge-TTS returns the same word count for Hindi; if not, the aligner (6.4) is the fallback.

Acceptance tests: lint rejects each banned phrase; `normalize_for_tts("73%")` -> "seventy three percent"; a draft with an unsupported claim is rewritten or the claim removed; a script whose tokens differ from beat text fails validation.

### 6.3 Planner (storyboard director)
Purpose: turn the script into a **story dict** that the existing `previews.create_job` accepts (section 2.1), so downstream code is unchanged in the first phase.

Output `story.json` = the story dict plus `"planner": {"template_counts": {...}, "visual_changes_per_10s": 4.0}`.
Slots:
1. `segmenter` (deterministic, required): group beats into 5-9 segments of 2-6 seconds (estimated from words), never splitting a sentence; segment 1 is the hook.
2. `visual_director` (required): `llm_visual_director` fills for each segment:
   - `stickman.template` from the **template library list** (6.5), `setting`, and 2-4 `cues` whose `on` word must occur in the segment text;
   - `footage.queries` (3 entries from specific to generic), `keywords` (1-3), `exclude` (words that signal wrong results), optional `start`.
   Fallback agent `rule_director`: template chosen by beat role (`hook`->`reaction`, `reveal`->`object_zoom`, ...), queries from noun phrases of the segment (keep the top 3 content words) plus the Brief topic, and **joker terms** (generic fallback queries such as "nature", "city", "sky", "water") as the last query, an idea taken from short-video-maker's fallback behavior.
3. `cue_anchorer` (deterministic, required): validates every cue; if `on` is not in the segment tokens (normalized as `timeline._norm`), replace with the nearest content word or drop the cue; enforce >= 1 cue per segment.
4. `continuity` (deterministic, required): no template used more than twice in a row; a visual change at least every 4 s; stickman `setting` constant unless the beat changes place; fails with a message the `visual_director` can repair from.

Acceptance tests: every produced story passes `timeline.build_storyboard` with a fake TTS; `resolve_cues` never raises; a story with 0 valid footage queries is rejected.

### 6.4 Voice (human-sounding narration)
This is the brain that decides whether it "feels like a person". Four ideas drive it: write for the ear (Writer), **perform** the text (phrase-level prosody and pauses), **choose a good voice and keep it consistent**, then **master the audio**.

Fact base [V]: Edge-TTS accepts only rate, volume and pitch; **custom SSML is not supported** (the service accepts only the SSML Edge generates). So expressiveness must come from phrase-level synthesis plus controlled pauses, not from SSML tags. Kokoro-82M is Apache-licensed, runs on CPU, and has Hindi voices `hf_alpha`, `hf_beta`, `hm_omega`, `hm_psi`, all graded C with minutes of training data, so Hindi quality is weaker than Edge neural voices. Kokoro voices work best on 100-200 token chunks and rush on long ones. Indic Parler-TTS (AI4Bharat) is Apache-2.0 and covers Hindi; its CPU speed on a 2-vCPU runner is **[U]**. Chatterbox is archived (retired research) and is not used.

Output `voice.json`:
```json
{ "persona": {"engine": "edge_tts", "voice": "en-US-GuyNeural", "base_rate": "+0%", "base_pitch": "+0Hz"},
  "utterances": [ {"id": "u1", "beat": "b1", "text": "string", "rate": "-4%", "pitch": "-2Hz", "volume": "+0%",
                   "pause_before_ms": 0, "pause_after_ms": 320, "start": 0.0, "end": 1.9} ],
  "audio_file": "narration.mp3", "audio_sha256": "...", "words": [{"word": "x", "start": 0.0, "end": 0.2}],
  "lufs": -14.1, "true_peak_db": -1.6, "engine_notes": [] }
```
Slots:
1. `casting` (required): `voice_caster` picks a persona from `data/voices.json` by language and niche. Keep 1 primary and 1 alternate persona per language so the channel has a recognizable voice; rotate only when the owner changes it. English starting set: Edge `en-US-GuyNeural`, `en-US-JennyNeural` (already in config) plus 2-3 more Edge neural voices to audition **[U: list available voices with `edge-tts --list-voices`]**. Hindi: `hi-IN-MadhurNeural`, `hi-IN-SwaraNeural` (already in config). New voices must be added to `config.json` `voices` or `make_voice` refuses them [V].
2. `performance_plan` (required): `performance_director` converts beats to utterances:
   - split at sentence ends and at commas when a phrase exceeds 10 words; one utterance <= 14 words;
   - per-utterance parameters from `beat.emotion` and `beat.pace`, bounded: rate in [-12%, +10%], pitch in [-6Hz, +4Hz], volume in [-2%, +6%] **[starting values, tune by listening: U]**;
   - pauses: comma 120-220 ms, sentence end 280-450 ms, beat boundary 500-800 ms, and a 600-900 ms "breath" before every `reveal`; `pause_after_ms` from the Writer overrides within bounds;
   - hook utterance slightly faster and brighter (+4% rate, +2Hz); reveal slower with lower pitch (-6% rate, -3Hz); CTA warm and slower;
   - deterministic jitter of +-3% on rate and +-1Hz on pitch from the seeded RNG so cadence is not metronomic.
   Fallback `flat_plan`: sentence split, fixed pauses, no jitter.
3. `synthesis` (required): agents in order `edge_tts` -> `kokoro` -> `indic_parler` (Hindi only, behind a timing gate).
   - `edge_tts`: call `edge_tts.Communicate(text, voice, rate=, pitch=, volume=, boundary="WordBoundary")` **per utterance** (or per 2 short utterances). Keep the existing 3-retry loop [V]. Collect `WordBoundary` words per utterance.
   - `kokoro`: `pip install kokoro soundfile` + system `espeak-ng` [V]; English voices (for example `af_heart`, graded A, and others from VOICES.md); Hindi voices as above; chunk 100-200 tokens; no native word timings.
   - `indic_parler`: description-controlled voice; use only if a measured synthesis time for a 30 s script is under 4 minutes on the runner **[U: measure]**.
   - There is deliberately **no robotic fallback** (such as plain espeak). If every engine fails the job ends `needs_attention`.
4. `assembly` (required): `editor` trims leading/trailing silence of each clip (`silenceremove`), inserts silence of the planned length (`anullsrc`), joins with 8-15 ms crossfades to avoid clicks, and computes global word times (clip offset + word offset). Output is one `narration.mp3`.
5. `alignment` (required): `engine_native` (Edge `WordBoundary`) -> `faster_whisper` (for Kokoro/Parler).
   `faster_whisper` algorithm: transcribe the mixed audio with `word_timestamps=True` (CPU, model `base` or `small`; **[U]** confirm API and license, believed MIT); normalize ASR words and script tokens with `timeline._norm`; match with `difflib.SequenceMatcher`; for unmatched script tokens interpolate times linearly between neighbors; require >= 90% direct matches else retry with the next larger model else fail. **Output must contain exactly one entry per script token** (contract 2.1).
6. `mastering` (required): `sound_engineer` runs one ffmpeg chain: `highpass=f=70`, light `acompressor` (about 2:1, slow attack), optional `deesser` **[U: availability in the runner's ffmpeg]**, then two-pass `loudnorm` to about -14 LUFS integrated, true peak <= -1.5 dBTP **[U: confirm YouTube's reference loudness before fixing -14]**. Optional (flag `room_tone`): mix -60 dBFS pink noise under pauses so silence is not digital-dead.
7. `voice_qa` (required, deterministic + ASR round trip): fail and re-run `performance_plan` with a different seed (max 2) if any: speaking rate outside 2.2-3.2 words/s (English) **[starting range, tune]**; a silence longer than 1.2 s; peak above -1 dBFS; ASR word error rate vs script above 8% **[starting threshold]**; fewer than 1 pause per 12 words.

Audition harness: `scripts/voice_audition.py` renders the same 20-word sample with every candidate persona to `output/voice_samples/` and uploads them as a Release so the owner can listen once and pick the channel voice. This is the human-in-the-loop part of "sounds human"; automated metrics cannot judge warmth.

Acceptance tests: with a fake TTS that returns timed words, assembled word times are monotonic and cover the script; loudness of a generated test tone after mastering is within +-1 LU of target (measured with ffmpeg `ebur128`); aligner maps a transcript with two dropped words and still returns the exact token count; mixing engines in one job is impossible (test forces a mid-job failure and asserts a full restart on the next engine).

### 6.5 Visuals (two directors, more sources, more variety)
Footage (realistic director). Slots:
1. `search` (required): providers in order **Wikimedia Commons** (existing, rights-clean [V]) -> **Pexels** -> **Pixabay**.
   - Pexels and Pixabay need keys (`PEXELS_API_KEY`, `PIXABAY_API_KEY`). Pixabay rules [V]: 100 requests per 60 s per key, responses must be cached 24 h, no systematic mass downloads, show where media comes from. Pexels limits and exact license wording: **[U]** (their docs returned 403 to our fetch): look up and record in the code comments; set `license` and `license_url` fields from their pages so I3 still passes.
   - Do not scrape Coverr or Mixkit (terms unknown **[U]**); the old scraper stays out of the director path.
   - Allowed license strings live in one allowlist in `realistic.py` (`license_ok`), extended explicitly; nothing is accepted by default.
2. `rank` (required): `clip_curator` scores candidates: portrait or tall crop-friendly, height >= 1080, length >= scene length, keyword hits in title/description, not used in the last 14 days (`data/clip_history.json`), sharpness via `quality._sharpness` [V]. Optional `vision_judge` (image-capable LLM on one poster frame) to reject off-topic clips **[U: confirm a free vision model]**.
3. `scene_fallback` (required): if a scene has no clip: retry with broader queries, then **joker queries**, then a stickman-style card for that scene rendered by the Node renderer (so the realistic video never fails whole because of one scene; the card is labeled in `sources` as `original_motion_graphic`). This replaces `MissingFootageError` aborting the job.
4. `grade_and_cut` (required): existing `_cut` plus consistent grade (`eq` contrast/saturation, same for all clips), 6-10 frame cross-dissolve (`xfade`) instead of hard cuts, slow Ken Burns on stills.
Rights record per clip is unchanged and complete (`source,title,creator,license,license_url,page_url,sha256,...`).

Stickman director. Needed: a **generic template library** (G5). Required templates (each a `function(S)` in `scenes.js`, drawn only from `S`, `since()`, `cueT()`, no randomness without a seed):

| Template | Use | Cues it should support |
|---|---|---|
| `reaction` | hook/surprise | `pop`, `think`, `wow` (Mia expression + Bram hop) |
| `explain_board` | explanation | `title`, `bullet1..3` appear on a whiteboard |
| `object_zoom` | reveal | `object` slides in, `zoom`, `label` |
| `compare` | contrast | `left`, `right`, `vs`, `winner` |
| `list_reveal` | lists/steps | `item1..4` appear with numbers |
| `timeline` | history/process | `t1..t4` markers move along a line |
| `chart_bar` | numbers | `bar1..3` grow, value labels |
| `story_scene` | narrative | simple location (street, kitchen, space) + character action |
| `cta_wave` | ending | Mia waves, channel name |
Keep the five existing templates (old jobs must still render, I6). Each template task includes golden-frame tests: render PNGs at fixed times with `render.js --frames` [V] and assert: size 1080x1920, not uniform, contains the ink color, and no exception for a missing cue. Rule: **an unknown template name must fall back to `reaction`**, not throw, so a bad Planner output never kills a job (change `render.js` accordingly).
Characters: keep Mia and Bram; allow a per-job `props` list from a fixed registry (laptop, phone, coin, clock, book, plant) to avoid unbounded drawing code.

Acceptance tests: a story using only new templates renders to a valid 1080x1920 file; Pexels fakes produce credit records that pass `director_remote.prepare_upload` rights checks; realistic render with one unresolvable scene completes with a labeled stickman card.

### 6.6 Thumbnail (one idea, real emotion, readable on a phone)
Purpose: a thumbnail a person would plausibly have made: one focal subject, 2-4 words, strong contrast, consistent channel look. Not "a video frame with the title pasted on top" (what `pipeline/thumbnail.py` does today).

Honest caveat **[U]**: on the Shorts feed the video plays, so a custom thumbnail matters mainly on the channel page, search and suggested surfaces. Verify in YouTube Help ("custom thumbnails" and Shorts) before spending effort beyond phase P4. `thumbnails.set` may require a verified channel **[U]**; the upload code already treats a thumbnail failure as non-fatal [V].

Output `thumbnails.json`:
```json
{ "concept": {"overlay_text": "THREE HEARTS", "emotion": "surprised", "focal": "octopus",
              "palette": {"bg": "#0b1020", "accent": "#ffb000", "text": "#ffffff"},
              "layout": "subject_right|subject_left|center_object|split"},
  "variants": [ {"id": "a", "file": "thumb_a_1280x720.jpg", "vertical": "thumb_a_1080x1920.jpg", "sha256": "...",
                 "scores": {"contrast": 7.2, "text_height_pct": 11.0, "legible_small": true, "clutter": 0.31}} ],
  "chosen": "a", "chosen_by": "judge|owner" }
```
Slots:
1. `concept` (optional): `llm_concept` proposes 3 concepts from Brief + Script: overlay text 2-4 words, at most 22 characters, **must not repeat the title** and must not promise something the video does not show; emotion and focal subject. Fallback `rule_concept`: the two most striking nouns/numbers from the hook.
2. `frame_scout` (required): sample frames every 0.25 s from each director's video (ffmpeg `select`), score each by sharpness (`quality._sharpness` [V]), luma contrast (standard deviation), center-weighted edge density as a subject proxy, and distance from scene cuts (>= 0.3 s away from any storyboard scene boundary, so no mid-transition frames). For the stickman video also render **dedicated hero frames** with `render.js --frames` [V] using a new template `thumb_hero` (big exaggerated expression of Mia or Bram, one prop, flat bright background); this gives the stickman channel a recognizable mascot look.
3. `compose` (required, deterministic, Pillow):
   - outputs 1280x720 (the standard thumbnail shape) and keeps the existing 1080x1920; max file size 2 MB **[U: confirm YouTube limit]**.
   - 16:9 from a 9:16 frame: sharp center subject over a blurred, color-graded fill of the same frame; never stretch.
   - optional subject cutout with `rembg`. **Use `u2net` or `isnet-general-use`; do not use the default model `bria-rmbg`, whose weights require a paid commercial agreement** [V: rembg README]. rembg itself is MIT [V]; each model's weight license must be checked before use **[U]**. Add a white 8 px outline and soft shadow so the subject pops.
   - text: heavy bold font with stroke and shadow, max 3 lines, safe margins 6% (avoid the bottom-right corner where the duration badge sits **[U: confirm]**). Bundle an OFL-licensed display font in `assets/fonts/` (**[U]** confirm the exact license file) and keep `NotoSansDevanagari-Bold` for Hindi (already a candidate in `thumbnail.py` [V]). Never render emoji (font gaps).
   - brand kit in `assets/brand/kit.json`: 3 palettes, one font per language, watermark position, mascot poses. All thumbnails read from it so the channel looks consistent.
4. `judge` (required): deterministic scores per variant: WCAG contrast ratio of text vs the pixels behind it >= 4.5; text height >= 8% of image height; **small-size legibility**: downscale to 168x94 and OCR it (`tesseract` via `pytesseract`, or `easyocr`; **[U]** pick one that installs cleanly on `ubuntu-latest`) and require the overlay text to be recovered; clutter (edge density) below a threshold. Optional `vision_judge` LLM comparison of top 2 **[U]**. Top variant becomes `chosen_by: judge`.
5. `publish` (required): thumbnails are stored like videos: encrypted media files so they are not public before approval (extend `build_preview_media.py`; the Pages JS already decrypts `YPV1` blobs, and must set the MIME type to `image/jpeg` for images). On Approve, the chosen thumbnail path must reach the queue item so `upload._resolve_asset(item, "thumbnail")` finds it (change `director_remote.prepare_upload`).
Owner control: the card shows 3 variants; a tap on one sets `chosen_by: owner` (dispatches a small `director-thumbnail.yml` that writes the choice). Default is the judge's choice, so doing nothing still works.

Acceptance tests: contrast and text-size checks fail on a deliberately bad variant; OCR check recovers the text on a good one; Hindi text renders with the Devanagari font (non-blank glyph pixels); 16:9 output is exactly 1280x720; no variant file exceeds 2 MB.

### 6.7 Packaging (title, description, tags)
Purpose: honest, searchable, human-sounding metadata, in the video's language.
Output `packaging.json` with the **same keys as `metadata.build_metadata`** (`channel,title,description,hashtags,tags,thumbnail_text,watermark,privacy,made_for_kids,category_id`) so `upload.py` and `public_manifest_check` stay untouched, plus `title_candidates[]` and `sources[]`.
Slots:
1. `titles` (required): `llm_titlesmith` writes 5 titles (<= 60 characters **[design]**, concrete words first, a curiosity gap that the video resolves, no false claims, no all-caps shouting); `llm_judge` picks; fallback `template_title` (today's behavior). Whether to keep the `#Shorts` suffix is an owner decision (section 15); currently it is appended [V].
2. `description` (required): line 1-2 are the hook (shown before "more"); then a 2-3 sentence summary; then **Sources** (titles + URLs from `brief.facts`); then footage credits (existing `with_credits`, which already enforces length [V]); then at most 3 hashtags. Limit 5000 characters [V in repo: truncation logic]. Fallback: current template.
3. `tags` (optional): 6-10 from topic nouns and niche; never misleading.
4. `compliance` (required): rule-based checks (no medical/financial advice phrasing, no claims of guaranteed results, language matches the audio). The synthetic-media disclosure field/wording is **[U]**: read YouTube's current policy and API field before setting anything; record the decision in section 15.
`_draft()` in `preview_publish.py` and the Pages-side manifest builder must read `packaging.json` instead of calling `build_metadata(..., "facts", ..., "en")` [V].

### 6.8 Critic (automatic quality judge)
Purpose: stop weak or risky videos before they reach the owner, and say why.
Agents (all run; any `fail` blocks):
- `tech_inspector` (deterministic): existing `verify_video` [V]; plus loudness window, `blackdetect`, `freezedetect`, caption coverage (every spoken word falls in a cue), no repeated clip in one video.
- `rights_auditor` (deterministic): every credit has license, license URL, title and page URL (I3); license in allowlist; no clip used more than 3 times across the last 14 days.
- `fact_auditor` (LLM `judge` profile, **different provider than the Writer**): re-check each claim against the stored source quotes; any unsupported claim fails.
- `policy_auditor` (LLM + word lists): flags medical/financial advice, hate/harassment, minors in danger, named living people in negative claims, copyrighted character names in text.
- `human_feel_auditor` (deterministic): script lint metrics (6.2), voice QA metrics (6.4), thumbnail legibility (6.6); gives a 0-100 score with the weakest area named.
Verdict `qa_report.json`: `{"verdict": "pass|retry|needs_attention", "retry": {"brain": "voice", "reason": "pause density too low"}, "scores": {...}, "findings": [...]}`.
Routing: `retry` re-runs exactly one brain with the reason appended to its prompt/parameters, max `critic_reroutes_per_brain` (2). After that: `needs_attention`, which shows the findings on the card and still lets the owner view the preview. A public-safe summary (verdict, scores, short findings) is stored in the manifest entry.

### 6.9 Memory and learning (later phase)
Stores in `data/memory/`: topics, hook style tags, title style tags, persona used, thumbnail variant chosen, views at 48 h and 7 d (extend `sync-views`, which already reads views [V]).
Agents: `stats_collector`; `style_bandit` (epsilon-greedy with epsilon 0.2, the same exploration rate `niche.py` already uses [V]) choosing hook style, title style, thumbnail layout; `exemplar_picker` returns the channel's top 5 hooks/titles as few-shot examples to the Writer and Packaging brains. Needs about 20 published videos before the signal is worth trusting **[design]**. Optional later: YouTube Analytics API for retention (needs extra OAuth scopes **[U]**).

---

## 7. Changes to existing code (exact, minimal)

| File | Change | Keeps working |
|---|---|---|
| `pipeline/directors/storyboard.py` | `SUPPORTED_VERSIONS = (1, 2)`; `validate` accepts both. v2 adds optional `language`, `brief_id`, `narration.persona`, `narration.engine`, `scenes[].visual`. `storyboard_hash` hashes the same keys for v1 and the v2 keys only when `version == 2`. | all v1 jobs and tests |
| `directors/stickman/render.js` | accept version 1 or 2; unknown template -> `reaction`; export new templates | v1 |
| `pipeline/directors/timeline.py` | `SPEECH_END_TARGET` and `SPEECH_END_RANGE` computed from `duration` (end within `[duration-2.2, duration-0.3]`); `build_storyboard` accepts a prebuilt narration (from the Voice brain) instead of calling TTS when `story["narration_prebuilt"]` is present | 20 s default path |
| `pipeline/previews.py` | `create_job_from_story(story, directors, narration=None, job_id=None)`; `create_job(slug)` calls it with `STORIES[slug]` | CLI and tests |
| `pipeline/directors/realistic.py` | multi-source `search`, scene fallback card, `xfade`, license allowlist; `select_footage` returns partial results instead of raising when a fallback card is allowed | `MissingFootageError` still raised when fallback is disabled (tests) |
| `pipeline/preview_publish.py`, `pipeline/director_remote.py` | read `packaging.json`; carry `thumbnail_path`; manifest gets `brief`, `trace_summary`, `qa`, `thumbnails`, `parent_job_id`, `mode` | public manifest check |
| `scripts/director_publish.py` | split into importable functions (`build_entries`, `ensure_release`, `publish_entries` already exist [V]) so the web workflow calls them with `GITHUB_TOKEN`; keep the CLI | local use |
| `config.json` | add voices; add `language` list for director; leave old keys for now | |
| `docs/director.js` | see section 9 | UI tests |

---

## 8. Workflows (all on GitHub Actions)

Concurrency fix (G10): generation takes minutes; approvals must not queue behind it.
- `yasgu-make` group: used only by `director-make.yml` for the long generation job.
- `yasgu-state` group: kept for any job that commits state. `director-make.yml` ends with a short **publish job** (needs: make) in `yasgu-state` that downloads the artifact, creates Releases, writes the manifest, commits and pushes (`git pull --rebase` then push, as the current workflows do [V]).

| Workflow | Trigger | Does |
|---|---|---|
| `director-make.yml` | cron daily + `workflow_dispatch` (inputs: `niche`, `language`, `topic` optional, `mode`: `new_video` or `new_take`, `parent_job`) | runs `scripts/director_make.py`: brains in order; uploads `output/previews/<job>` as an artifact; then publish job |
| `director-regenerate.yml` | dispatch from Pages | add input `mode`: `visuals` (today's behavior), `voice` (child job, same script, new performance), `script` (child job, same brief, new draft), `topic` (new job) |
| `director-thumbnail.yml` | dispatch from Pages | records the owner's chosen thumbnail variant for an entry |
| `director-review.yml` | unchanged | approve and upload / reject |
| `healthcheck.yml` | daily cron | a tiny request to each provider, lists models, checks secrets exist (names only), checks Edge-TTS and Commons reachable; writes `data/health.json`; fails visibly |
| `housekeeping.yml` | weekly | prunes draft Releases of rejected/superseded jobs, `output` cache, old `data/` logs |
| `sync-views.yml` | unchanged for now | later also feeds Memory |
| `ci.yml` | on push | add `node --check` for new JS, run all tests |

Job contract for `director_make.py`: `JOB_ID` is created first; each brain writes its artifact; a re-run with the same `JOB_ID` resumes. Exit codes: 0 ready, 3 needs_attention (artifacts kept, entry published with a visible reason), 1 unexpected error. `workflow_dispatch` inputs are passed through `env:` only, never interpolated into shell text (existing rule [V]).
Install steps in the make job: `apt-get install ffmpeg fonts-dejavu-core fonts-noto-core espeak-ng`, Python deps, Node deps for the stickman renderer; heavy optional dependencies (kokoro, faster-whisper, rembg, pytesseract) go in `requirements-optional.txt` and are installed only when a slot needs them (keeps the common path fast). Cache `~/.cache/huggingface` and `~/.rembg` with the Actions cache (10 GB per repo limit [V]).

---

## 9. Pages UI changes (`docs/director.js`, `docs/director.css`, `docs/index.html`)
Constraints: CSP stays `script-src 'self'; style-src 'self'`; no inline styles or scripts [V]; the UI test `tests/ui/director_ui_check.mjs` encodes the DOM contract (cards with `data-key`, `.player`, `button[data-act]`, `aria-describedby` on every action) and must be updated deliberately when it changes.
Add:
1. **New video** button (dispatches `director-make.yml`) with a small sheet: niche (optional), language, "surprise me" default.
2. **Regenerate menu**: Visuals / Voice / Script / Topic (maps to `mode`). Hints under each: what changes, what stays.
3. **Thumbnail picker**: 3 variants (decrypted like videos); tap to choose; badge "judge pick".
4. **Why this video**: collapsible panel showing the brief angle, sources list, QA verdict with scores, and the "How this was made" trace summary (agent names, any `degraded` flag).
5. **Needs attention** state: shows findings; preview still playable; Regenerate offered.
6. Job history drawer (later): latest job per director is shown today [V `latestPerDirector`]; with many jobs the drawer lists the last 10.
Image decryption reuses `loadVideo`'s routine with `type: image/jpeg`.

---

## 10. Providers, keys and limits

| Need | Primary | Fallbacks | Key (GitHub secret) | Facts |
|---|---|---|---|---|
| LLM | Groq | Gemini -> OpenRouter `:free` -> Cloudflare | `GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, `CF_ACCOUNT_ID`, `CF_API_TOKEN` | OpenRouter free 20/min and 50 or 1000/day [V]; CF 10,000 Neurons/day [V]; Gemini per project [V]; Groq [U] |
| Voice | Edge-TTS | Kokoro (en, hi) -> Indic Parler (hi) | none | Edge has no SSML [V]; Kokoro Apache weights, Hindi graded C [V]; Parler Apache-2.0 [V] |
| Alignment | Edge word events | faster-whisper | none | license [U] |
| Footage | Commons | Pexels -> Pixabay | `PEXELS_API_KEY`, `PIXABAY_API_KEY` | Pixabay 100/60 s, cache 24 h [V]; Pexels [U] |
| Topics | Wikipedia feed | Hacker News, LLM, own stats, bank | none | endpoints [U] |
| Thumbnail | Pillow | rembg (u2net) | none | avoid `bria-rmbg` default [V] |
| Notify | ntfy | Telegram | `NTFY_TOPIC` or `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | free; [U] details |
| Upload | YouTube Data API | none | existing | default 10,000 units/day, `videos.insert` 100/day bucket [V] |
Owner action (once): create the accounts, add the secrets in GitHub (Settings > Secrets and variables > Actions). **Keys never go in chat, code, logs or the manifest.** Optional: a one-time $10 OpenRouter top-up lifts the free-model cap from 50 to 1000 requests/day [V]; free models stay free.

---

## 11. Test strategy
- Unit tests per agent with fakes; no network. Provider fakes implement the same `complete()`/`search()`/`tts()` signatures.
- Contract tests: every brain output validates against `schemas.py`; Planner output passes `timeline.build_storyboard` + `storyboard.validate`; Packaging output passes `public_manifest_check`.
- Property tests: `normalize_for_tts` output has no digits or symbols; the cue anchorer never leaves a cue whose word is absent; assembled word times are strictly increasing.
- Audio tests: synthetic tones through `mastering` -> measured LUFS and true peak via ffmpeg `ebur128`/`loudnorm` print.
- Visual tests: golden-frame smoke test per stickman template (non-uniform, correct size, ink color present); thumbnail checks (contrast, size, OCR, 1280x720).
- Failure-injection tests: provider 429 -> next provider; invalid JSON -> repair -> next; Edge-TTS down -> Kokoro; all voices down -> `needs_attention`; Commons empty for a scene -> fallback card.
- UI test (`director_ui_check.mjs`): update for new controls, keep the old assertions that still apply (approve targets exact sha, stale approvals refused, etc.).
- Live smoke tests live only in `healthcheck.yml` (network, secrets), never in `pytest`.
- Every task adds tests; CI must stay green; current baseline is 38 director tests [V].

---

## 12. Task list (execute in order; each is one PR)

Legend: files are new unless marked (M). DoD = Definition of Done.

### P0: foundation and web-only creation
- **T-01 Brains core.** `pipeline/brains/{core,config,state,schemas,lint}.py`, `brains.json`. DoD: unit tests for slot fallback (retry, repair, next agent, degrade, stop), trace written, resume skips finished brains.
- **T-02 Storyboard v2 + variable duration.** (M) `storyboard.py`, `timeline.py`, `render.js`, `previews.py` (`create_job_from_story`). DoD: a 30 s fake-TTS job builds and validates; all existing director tests still pass.
- **T-03 LLM router.** `pipeline/brains/llm.py`. Look up each provider's current API shape first; write the endpoint and JSON-mode flag in a class comment. DoD: tests with faked HTTP for 429 cooldown, JSON repair, provider order from `brains.json`; `healthcheck` prints model list.
- **T-04 Web publish path.** (M) `scripts/director_publish.py` into functions; new `scripts/director_make.py` skeleton that builds a job from a **fixed** story and publishes it from Actions with `GITHUB_TOKEN`; `director-make.yml`; concurrency split. DoD: a manual workflow run creates a new job visible on the Pages UI without any laptop step.
- **T-05 Strategist.** `strategist.py` + `data/topic_bank.json` (owner reviews). Look up Wikipedia feed shape first. DoD: tests in 6.1; a run produces `brief.json` with sourced facts.
- **T-06 Writer.** `writer.py`, `lint.py` rules, `data/pronunciations.json`. DoD: tests in 6.2; run yields a script passing lint and fact mapping.
- **T-07 Planner + generic stickman templates (first 3).** `planner.py`; (M) `scenes.js` adds `reaction`, `explain_board`, `object_zoom`; unknown-template fallback. DoD: planner tests; golden-frame tests; end-to-end **new topic video rendered by the stickman director from the web**.
  Milestone M1: tap "New video" -> new topic, stickman version ready to review. (Voice still plain Edge-TTS.)

### P1: voice that sounds human
- **T-08 Voice brain core.** `voice.py` (brains): casting, performance plan, Edge per-utterance synthesis, assembly, native alignment, mastering, voice QA. DoD: tests in 6.4 with fake TTS; audio measurements on a real Edge-TTS sample (run in `healthcheck`, saved as artifact).
- **T-09 Audition harness.** `scripts/voice_audition.py` + workflow; owner picks the channel persona; saved in `data/voices.json`. DoD: owner confirms a voice (human decision).
- **T-10 Kokoro + faster-whisper fallback.** `requirements-optional.txt`, agents, aligner. DoD: forced-failure test restarts the whole job on Kokoro; aligner test with dropped words.
- **T-11 Hindi path.** verify word-count behavior; add Parler only if the timing gate passes. DoD: a Hindi job completes with Edge; fallback tested with fakes.

### P2: realistic visuals and more stickman scenes
- **T-12 Footage providers.** Pexels, Pixabay agents, license allowlist, cache, `clip_history`. DoD: rights-record tests; Pixabay 24 h cache test.
- **T-13 Curator, scene fallback card, grade, xfade.** DoD: a job with an unresolvable scene still renders; credits stay complete.
- **T-14 Remaining stickman templates.** `compare`, `list_reveal`, `timeline`, `chart_bar`, `story_scene`, `cta_wave`. DoD: golden-frame tests each.
  Milestone M2: both directors produce good new-topic videos with a human-sounding voice.

### P3: thumbnail, packaging, critic
- **T-15 Thumbnail brain** (6.6) incl. `thumb_hero` template, brand kit, fonts, encrypted media, Pages picker, `director-thumbnail.yml`, upload hookup. DoD: tests in 6.6; thumbnail reaches `thumbnails.set` in a dry-run test of `upload` with a fake client.
- **T-16 Packaging brain** (6.7) + `_draft` change. DoD: manifest passes `public_manifest_check`; title/description tests.
- **T-17 Critic brain** (6.8) + reroute logic in the orchestrator. DoD: failure-injection tests; findings visible on the card.
- **T-18 UI pass** (section 9) + updated `director_ui_check.mjs`. DoD: UI check green on mobile and desktop widths.
  Milestone M3: complete flow with QA gate.

### P4: operations
- **T-19 Notifications** (ntfy/Telegram), **T-20 healthcheck.yml + System strip on the UI**, **T-21 housekeeping.yml**. DoD: forced provider outage shows red on the strip; weekly prune test with fakes.

### P5: learning
- **T-22 Memory brain** (6.9) and `sync-views` hook. DoD: bandit unit tests; few-shot exemplars appear in Writer prompt tests.

### P6: retire the old pipeline (section 13)
- **T-23 Retirement PR.** DoD: grep proof, full tests green, CI green.

---

## 13. Retiring the daily pipeline (do last, with proof)
Keep (the director path imports them): `pipeline/{config,runlog,budget,queue,upload,metadata,render,quality,thumbnail,voice,previews,preview_publish,preview_media,preview_auth,director_remote}.py`, `pipeline/directors/`, `directors/stickman/`, `scripts/{director_*,build_preview_media,check_secrets,cloud_control,sync_views,get_youtube_token,setup_youtube_secrets}.py`, workflows `director-*`, `deploy-pages`, `ci`, `cloud-control`, `sync-views`, `verify-connection`.
Candidates to remove: `scripts/daily_render.py`, `scripts/field_stories.py`, `scripts/queue_action.py`, `scripts/publish_item.py`, `pipeline/produce.py`, `pipeline/niche.py`, `pipeline/stock.py`, `pipeline/script.py` (BUILTIN bank), `pipeline/captions.py`, `pipeline/graphics.py`, workflows `daily-render.yml`, `queue-action.yml`, `upload-approved.yml`, the local `dashboard/` app, `docs/studio.html`, `docs/app.js`, `docs/previews.js`, `docs/styles.css`, `mcp/`.
Procedure for each candidate: (1) `grep -R "<module>"` across kept code, tests and workflows; (2) if anything kept imports it, keep it; (3) delete its tests only if the test targets the deleted module; (4) run `python -m pytest -q` and CI; (5) one PR, easy to revert. `queue/queue.json` stays because the upload gate uses queue items [V].

---

## 14. Risks
| Risk | Handling |
|---|---|
| Free tiers change | provider chain, `healthcheck.yml`, `topic_bank` and flat plans as floor |
| Edge-TTS is unofficial and may break | Kokoro fallback; healthcheck; never ship a robotic voice |
| Voice still sounds flat | audition harness, tunable plan parameters in `brains.json`, owner listens once per persona |
| Hallucinated facts | claims map to fetched quotes; second-provider fact audit; sources in description |
| YouTube policy on automated/mass-produced or synthetic content **[U: read current policy]** | human approval stays; original script and narration per video; honest metadata; disclosure per policy decision |
| Licenses (footage, fonts, models) | one allowlist, per-clip records (I3), model/font license checked in the task that adds them |
| Job runs long on 2 vCPU | `job_minutes` limit, optional deps only when needed, Actions cache, resume |
| Approvals blocked by generation | concurrency split (section 8) |
| Repo growth | media in Releases, housekeeping, `output/` not committed |
| Scheduled workflows paused after inactivity **[U]** | daily commits plus healthcheck heartbeat |

---

## 15. Open decisions (owner) and unverified list

Decisions needed (agents must not assume):
1. Languages for the next month: English only, Hindi only, or both?
2. Keep the `#Shorts` suffix in titles?
3. Notification channel: ntfy or Telegram?
4. Keep the kids niche (Made-for-Kids rules) or drop it?
5. Buy the one-time $10 OpenRouter credit?
6. Which Edge voice becomes the channel voice (decided after T-09)?
7. Synthetic-media disclosure wording (after reading the policy).

Verified during this research [V]: repo contracts in section 2; OpenRouter free limits; Gemini per-project limits and no free image generation; Cloudflare 10,000 Neurons/day and model prices; Pixabay limits and rules; YouTube default quota and the 100/day `videos.insert` bucket; Kokoro license, CPU use and Hindi voices with grades; Edge-TTS has no custom SSML; Indic Parler-TTS Apache-2.0; Chatterbox archived; rembg MIT and the `bria-rmbg` commercial-license trap; GitHub Actions free on public repos and cache/artifact limits.
Unverified [U], to be looked up in the named task: Groq limits and API shape (T-03); Gemini endpoint and free model ids (T-03); Cloudflare REST shape (T-03); Wikipedia feed shape and UA policy (T-05); Hacker News endpoint (T-05); faster-whisper API and license (T-10); Kokoro and Parler CPU speed on `ubuntu-latest` (T-10, T-11); Edge-TTS Hindi word counts (T-11); Pexels limits and license wording (T-12); font license (T-15); YouTube thumbnail limits, Shorts thumbnail behavior, channel verification (T-15); `deesser` in runner ffmpeg and the YouTube loudness reference (T-08); YouTube synthetic-media disclosure (T-16); OCR package choice (T-15); scheduled-workflow inactivity rule (T-20).

Ideas taken from open-source projects (ideas only; check each license before copying any code):
- MoneyPrinterTurbo: topic -> script -> footage -> subtitles -> video, many interchangeable LLM providers, Pexels/Pixabay sourcing, WebUI plus API.
- ShortGPT: an LLM-oriented JSON editing description, EdgeTTS multi-language, persistent job memory.
- short-video-maker (archived): Kokoro TTS + Whisper captions + stock footage, generic fallback search terms when nothing matches, small model sizes for low-resource runners, an MCP/REST wrapper.
- stickman-video-director (named in `stickman.py`): skeletal rig, eased keyframes, timeline-driven scenes.
