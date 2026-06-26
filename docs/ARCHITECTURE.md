# Architecture

Two layers. The **stages** in `src/clips/` are pure functions that do one thing each. The **orchestrators** in `clips_auto/` string them together. Nothing here needs a database, queue, or web server — it's files in, files out, plus the OpenAI and YouTube APIs.

## The run, end to end

```
                       channel.yaml + .env
                              │
            ┌─────────────────┴─────────────────┐
            │            clips_auto/plan.py       │   ← the hourly orchestrator
            └─────────────────┬─────────────────┘
                              │
   providers/*.py  ──topics──▶│
                              ▼
   discover.py  ── YouTube Data API search ──▶ pick first fresh, unseen source
                              │
              ┌───────────────┴───────────────┐
       talking/auto                        highlights
              │                                 │
   src/clips/fetch.py                  src/clips/fetch.py
   src/clips/transcribe.py             clips_auto/highlights.py
   src/clips/select.py   (gpt-4o)        (audio-energy peaks +
   src/clips/reframe.py  (9:16 ASD)       9:16 blurred-pad render)
   clips_auto/captions_ff.py (libass)
              │                                 │
              └───────────────┬───────────────┘
                              ▼
                   clips_auto/make_post.py   → posts/*.txt
                              ▼
                   clips_auto/upload_run.py  → YouTube (private)
                              ▼
                   clips_auto/state/seen_sources.json   (dedupe ledger)
```

## Stages (`src/clips/`)

| File | Stage | What it does |
|------|-------|--------------|
| `fetch.py` | 1 | Download the source with yt-dlp (pytubefix fallback), extract mono 16 kHz audio. |
| `transcribe.py` | 2 | Word-level transcript via OpenAI Whisper. (Local CPU alternative: `clips_auto/transcribe_local.py`.) |
| `select.py` | 3 | gpt-4o (through `instructor`) picks the strongest self-contained moments as line-index ranges, scored Hook / Hold / Shareability. |
| `reframe.py` | 4 | Crop to 1080×1920 following the active speaker's face (mediapipe FaceMesh); centre-crop fallback. Original audio preserved. |
| `ffmpeg.py`, `types.py` | — | Shared ffmpeg wrapper and the typed hand-offs between stages. |

The selection step scores **attention** (Hook/Hold/Shareability), never clicks or conversions — per-post link attribution isn't possible on Shorts/Reels/TikTok, so the engine optimises for what it can actually see.

## Orchestrators (`clips_auto/`)

| File | Role |
|------|------|
| `plan.py` | The hourly autopilot. Config → provider topics → discover → dedupe → pipeline → post text → upload. |
| `run_local.py` | The talking pipeline as one in-process call (also usable standalone on a single URL). |
| `highlights.py` | Audio-peak detection + 9:16 blurred-pad render for goals/big moments. No ML, no API. |
| `captions_ff.py` | Kinetic word-by-word captions via ffmpeg + libass (a Remotion-free caption burner). |
| `make_post.py` | Turns a run's `manifest.json` into titles, captions, hashtags, pin-comments. |
| `upload_run.py` | Uploads a run to YouTube; private by default; `uploaded.json` ledger prevents double-posting. |
| `_step.py` | A checkpointed, one-stage-at-a-time harness for sandboxes with short time budgets. Not needed on a normal machine. |

## Why captions are burned with libass, not Remotion

The original product rendered captions with Remotion (a Node/Chromium renderer). `captions_ff.py` reproduces the same CapCut-style rolling word highlight with an ASS karaoke track compiled straight into ffmpeg — no browser, no Node, runs anywhere ffmpeg does. Same `(clip, words, out)` contract, so it's a drop-in.

## State & output

- `clips_auto/runs/<timestamp>/` — one folder per run: `clip_NN.mp4`, posters, `manifest.json`, `posts/`, `uploaded.json`. Gitignored.
- `clips_auto/state/seen_sources.json` — every source video ever clipped, so runs never repeat. Gitignored.
- `output/clips/<job_id>/` — scratch for downloads/intermediates. Gitignored.

## Extending it

- **New "what to clip"** → add a provider (see [PROVIDERS.md](PROVIDERS.md)).
- **Better speaker tracking** → replace `reframe._speaker_path` with a trained ASD model; callers and the render path don't change.
- **Different caption look** → edit the style constants at the top of `captions_ff.py`.
- **Another destination** (TikTok/IG) → add an uploader alongside `upload_run.py`; `make_post.py` already writes platform-specific captions.
