# Setup

From zero to a first private upload. ~15 minutes, most of it waiting on Google.

## 1. Install

```bash
git clone https://github.com/<you>/shorts-autopilot.git
cd shorts-autopilot
python -m venv .venv && source .venv/bin/activate   # optional but recommended
pip install -r requirements.txt
```

Python 3.10+ . ffmpeg ships with the install (`imageio-ffmpeg`), so there's nothing else to install. `mediapipe` (active-speaker tracking) is optional — if it won't install on your platform, delete that line from `requirements.txt` and the reframe stage centre-crops instead.

## 2. Get your keys

You need a Google Cloud project and an OpenAI key.

**YouTube Data API key (discovery)**
1. Go to [console.cloud.google.com](https://console.cloud.google.com), create or pick a project.
2. *APIs & Services → Enable APIs and Services* → enable **YouTube Data API v3**.
3. *Credentials → Create credentials → API key*. Copy it.

**OpenAI key (transcribe + select)** — from [platform.openai.com/api-keys](https://platform.openai.com/api-keys).

**YouTube OAuth client (uploading)** — only if you want auto-upload. Same project: *Credentials → Create credentials → OAuth client ID → Desktop app*. Copy the client ID and secret. Full details, including the consent-screen step, in [YOUTUBE_AUTH.md](YOUTUBE_AUTH.md).

## 3. Configure

```bash
cp .env.example .env          # paste your keys
cp config.example.yaml channel.yaml
```

Edit `channel.yaml`: set your `niche`, 3–8 `keywords`, and confirm `post.privacy` (leave it `private` to start). Both files are gitignored.

## 4. Verify, then run

```bash
python clips_auto/plan.py --explain    # no keys touched — shows the plan
python clips_auto/plan.py --dry-run    # uses YOUTUBE_API_KEY — shows the real pick
python clips_auto/plan.py --no-upload  # makes clips on disk, uploads nothing
```

Open the newest folder under `clips_auto/runs/` and watch a clip. Happy with it?

```bash
python clips_auto/plan.py              # full run; uploads as private
```

The first upload opens a browser once to authorise your channel, then caches a token so future runs are silent.

## 5. Put it on a schedule

See [SCHEDULING.md](SCHEDULING.md) — Claude Cowork, cron, or Windows Task Scheduler.

## Common first-run issues

- *`YOUTUBE_API_KEY is not set`* — your `.env` isn't being read. Run from the repo root.
- *`No suitable moments`* — the source had little speech; the next run picks a different one, or widen `keywords`.
- *Download fails / "Sign in to confirm you're not a bot"* — see [TROUBLESHOOTING.md](TROUBLESHOOTING.md).
