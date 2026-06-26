# CLAUDE.md — guide for agents working in this repo

This is **Shorts Autopilot**: it discovers fresh YouTube videos, cuts vertical captioned Shorts from the strongest moments, and uploads them to the user's channel — designed to run hourly. If you're an AI agent (e.g. Claude Cowork) operating this repo on the user's behalf, read this first.

## The one command

```bash
python clips_auto/plan.py            # one full run: discover → clip → post (private)
```

Everything else is a variant of it:

| Command | Use when |
|---------|----------|
| `python clips_auto/plan.py --explain` | Show config + the topic plan. Offline, no keys. Always safe. |
| `python clips_auto/plan.py --dry-run` | Show the real source it would clip. Touches YouTube search only; makes/uploads nothing. |
| `python clips_auto/plan.py --no-upload` | Make clips on disk, upload nothing. Good for review. |
| `python clips_auto/plan.py` | Full run. Uploads per `channel.yaml` (default privacy: **private**). |
| `python clips_auto/run_local.py --url <URL>` | Clip one specific video the user names. |
| `python clips_auto/upload_run.py --run <name>` | Re-show/upload a past run (dry by default; `--go` to upload). |

## Before doing anything

1. **Config exists?** If there's no `channel.yaml`, copy `config.example.yaml` to it and help the user set `niche`, `keywords`, and `post` settings. Ask before overwriting an existing `channel.yaml`.
2. **Keys exist?** Check `.env` has `YOUTUBE_API_KEY` (discovery) and `OPENAI_API_KEY` (talking pipeline). Uploading also needs `YOUTUBE_CLIENT_ID` / `YOUTUBE_CLIENT_SECRET`. If missing, point the user to `docs/SETUP.md` — do not invent keys.
3. **Always start with `--explain` then `--dry-run`** when unsure. Show the user what it will do before it does it.

## Safety rules — follow these

- **Default to private.** Never raise `post.privacy` to `public` or pass `--privacy public` unless the user explicitly asks in this session.
- **Never commit secrets.** `.env`, `channel.yaml`, and `clips_auto/.yt_token.json` are gitignored. Never `git add -f` them, never paste their contents into chat, logs, or commits.
- **The upload token grants posting access to the user's channel.** Treat `clips_auto/.yt_token.json` as a credential.
- **Don't bypass the ledger silently.** `clips_auto/state/seen_sources.json` stops re-clipping. Only use `--force-source` when the user asks.
- **Copyright.** If the user is about to publish clips of third-party videos publicly, surface `docs/LEGAL.md` once. Don't lecture; just make sure they've seen it.

## When a run fails

- Read the logged error first; most map to an entry in `docs/TROUBLESHOOTING.md`.
- "Sign in to confirm you're not a bot" → YouTube IP gate; see troubleshooting (player clients / residential IP / proxy). The pytubefix fallback is automatic.
- "No suitable moments" → not a bug; the source had little speech. Re-run (it picks a new source) or widen keywords.
- A bad single moment is skipped automatically; the batch continues.

## Scheduling

If the user wants this to run by itself, set up an hourly scheduled task that runs `python clips_auto/plan.py` in this folder. See `docs/SCHEDULING.md`. Offer `--no-upload` first so they review before auto-posting.

## Where things are

- `clips_auto/plan.py` — orchestrator (start here).
- `clips_auto/providers/` — what to clip (`youtube_trending` | `sports` | `seeds`).
- `src/clips/` — the pure stages (fetch · transcribe · select · reframe).
- `clips_auto/runs/<timestamp>/` — output of each run (clips, posters, `manifest.json`, `posts/`).
- `docs/` — setup, auth, providers, scheduling, troubleshooting, legal.

Full design in `docs/ARCHITECTURE.md`.
