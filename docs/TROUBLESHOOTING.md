# Troubleshooting

## Download fails: "Sign in to confirm you're not a bot"

YouTube rate-limits and bot-gates datacenter/cloud IPs. On a home/residential connection this is rare; on a VPS or cloud runner it's common.

What helps, in order:
1. **Run from a residential IP** (your own machine, or Claude Cowork on your desktop). Simplest fix.
2. **Rotate yt-dlp player clients.** Set in `.env`:
   ```
   YTDLP_PLAYER_CLIENTS=tv_embedded,mweb,android,web
   ```
   These hit different YouTube endpoints; one often works when another is gated.
3. **The pytubefix fallback** kicks in automatically when yt-dlp sees a bot-check phrase — it speaks YouTube's mobile API directly.
4. **Route egress through a proxy.** On cloud runners the proven fix is a Cloudflare WARP SOCKS5 proxy; yt-dlp and pytubefix honour `HTTP_PROXY` / `HTTPS_PROXY` automatically, no code change.

## `YOUTUBE_API_KEY is not set`

`.env` isn't being loaded. Run from the repo root (the code looks for `.env` next to the repo), and confirm the file is named exactly `.env`, not `.env.txt`.

## `quotaExceeded` from the Data API

You've used the 10,000-unit daily quota (each search ≈ 100 units). Either you're running discovery far too often, or another app shares the project. Request more quota in Cloud Console, or slow the schedule.

## "No suitable moments were found"

The selector found nothing clip-worthy — usually a source with little continuous speech (music videos, gameplay, montages). The next run picks a different source. For the `youtube_trending` provider, add more conversational keywords ("interview", "podcast", "explained", "reaction").

## mediapipe won't install / import errors

`mediapipe` is optional. If it fails to install on your Python/OS, remove its line from `requirements.txt` — reframe falls back to a stable centre crop. If it installs but errors at runtime, you likely have a version ≥ 0.10.30 (which removed the `solutions` API this uses): `pip install "mediapipe<0.10.30"`. Or skip face tracking entirely:

```
CLIPS_SKIP_FACE_DETECTION=1
```

## ffmpeg / libass errors

ffmpeg is bundled by `imageio-ffmpeg`, so you shouldn't need a system install. If captions fail with a font error, the libass build can't find the font — `DejaVu Sans` is assumed. Install DejaVu fonts, or change `FONT` at the top of `clips_auto/captions_ff.py` to one you have.

## Upload rejected / stuck on private

New or unverified channels can have all uploads forced to private and a low daily cap. Phone-verify the channel in YouTube Studio. Also confirm your OAuth consent screen lists you as a **test user** (see [YOUTUBE_AUTH.md](YOUTUBE_AUTH.md)).

## Token expired after a few days

OAuth apps in "Testing" mode issue refresh tokens that can expire after 7 days. Either re-authorise (delete `clips_auto/.yt_token.json` and run again) or move the consent screen to "In production".

## It re-clips nothing / "Nothing fresh to clip"

Every source you've clipped is logged in `clips_auto/state/seen_sources.json` and skipped. If you want to reclip, delete that file or pass `--force-source`. If it genuinely can't find anything new, widen `keywords` or increase `lookback_days`.

## Everything is slow

The heavy cost is transcription and reframe, both per selected clip. Lower `clips.max_per_source`, use shorter sources (`max_source_sec`), set `CLIPS_SKIP_FACE_DETECTION=1`, or switch the talking pipeline to the local `faster-whisper` path to cut API round-trips.
