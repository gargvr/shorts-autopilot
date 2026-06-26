---
name: run-channel
description: Run the Shorts Autopilot clipping channel in this repo — discover a fresh YouTube source, cut captioned vertical Shorts from its best moments, and upload them (private by default). Use when the user says "run my channel", "make today's shorts", "clip something", "what would it post", or wants to set up hourly auto-posting. Only applies inside a shorts-autopilot checkout (a repo containing clips_auto/plan.py).
---

# Run the channel

You are operating a Shorts Autopilot repo. The whole engine is one command: `python clips_auto/plan.py`. Your job is to run it safely and report what happened. Read `CLAUDE.md` in the repo root if you haven't.

## Step 1 — Pre-flight (always)

1. Confirm you're in a shorts-autopilot checkout: `clips_auto/plan.py` exists.
2. **Config:** if `channel.yaml` is missing, copy `config.example.yaml` → `channel.yaml`, then ask the user for their niche and 3–8 keywords and set them. Don't overwrite an existing `channel.yaml` without asking.
3. **Keys:** check `.env` exists with `YOUTUBE_API_KEY` and `OPENAI_API_KEY` (and the two `YOUTUBE_CLIENT_*` if they want uploads). If anything's missing, stop and point to `docs/SETUP.md`. Never fabricate keys.

## Step 2 — Show the plan before doing work

Run and summarise for the user:

```bash
python clips_auto/plan.py --explain     # offline: provider + topic plan
python clips_auto/plan.py --dry-run     # the actual source it would clip right now
```

Tell them which source it picked and which pipeline (talking vs highlights) will run.

## Step 3 — Make the clips

Unless they've said "upload", make clips without posting first so they can review:

```bash
python clips_auto/plan.py --no-upload
```

Report the run folder (`clips_auto/runs/<timestamp>/`), how many clips, their titles, and durations from `manifest.json`. Offer to show a clip.

## Step 4 — Upload (only when they're ready)

```bash
python clips_auto/plan.py               # uploads at channel.yaml privacy (default: private)
```

- **Keep privacy private** unless the user explicitly asks for unlisted/public *this session*. Never default to public.
- The first upload opens a browser once for YouTube consent; tell the user to expect it.
- Re-running never double-posts (an `uploaded.json` ledger per run guards it).

## Step 5 — Offer to schedule

If they want it hands-off, set up an hourly scheduled task that runs `python clips_auto/plan.py` in this folder (see `docs/SCHEDULING.md`). Suggest starting with `--no-upload` or `privacy: unlisted` until they trust the output.

## Guardrails

- Never commit or print `.env`, `channel.yaml`, or `clips_auto/.yt_token.json`.
- Use `--force-source` only on request (it bypasses the dedupe ledger).
- If they're about to go public with third-party footage, make sure they've seen `docs/LEGAL.md` once — briefly, no lecture.
- On errors, check `docs/TROUBLESHOOTING.md` before improvising. A bot-gate on download is common on cloud IPs and usually resolves via player-client rotation or running on a residential connection.
