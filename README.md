# Shorts Autopilot

Point it at a niche. It finds fresh long-form videos, cuts the strongest moments into vertical Shorts, burns kinetic captions, and uploads them to your YouTube channel — on a schedule, by itself.

<!-- DEMO GIF goes here before launch (15–25s): channel.yaml → terminal run → 9:16 captioned output → private YouTube upload.
     Record it, save as docs/demo.gif, then replace this comment with:  ![Shorts Autopilot demo](docs/demo.gif) -->

One config file describes your channel. One command runs an hour of work. Put that command on an hourly schedule (cron, Task Scheduler, or a **Claude Cowork** scheduled task) and the channel runs without you.

```
keywords ─▶ discover ─▶ fetch ─▶ transcribe ─▶ select ─▶ reframe 9:16 ─▶ captions ─▶ post text ─▶ upload (private)
            YouTube      yt-dlp    Whisper       gpt-4o     active-speaker   libass                  YouTube
            Data API                             moments    crop
```

> **Defaults are safe.** Uploads go out as **private** until you change `post.privacy`. Run `--dry-run` to see exactly what it would post before anything leaves your machine.

---

## What it actually does

Every run (`python clips_auto/plan.py`):

1. **Plan** — reads `channel.yaml` and asks a discovery *provider* what to clip right now.
2. **Discover** — searches the YouTube Data API for the most-viewed *recent* uploads that match, long enough to mine but short enough to stay cheap.
3. **Pick** — takes the first fresh, on-topic source you haven't already clipped. A JSON ledger remembers every source, so each run moves on to something new.
4. **Cut** — runs the right pipeline:
   - **talking / auto** → transcribe, let gpt-4o pick the strongest self-contained moments, crop each to 9:16 following the active speaker's face, burn word-by-word captions.
   - **highlights** → find the loudest crowd/commentary peaks (goals, big moments) and render them as a 9:16 blurred-pad clip with the original commentary.
5. **Write** — generates ready-to-paste titles, captions, hashtags, and a pin-comment for each clip.
6. **Post** — uploads every clip to YouTube at your chosen privacy (default **private**), skipping anything already uploaded.

The result lands in `clips_auto/runs/<timestamp>/`: finished `clip_NN.mp4` files, poster frames, a `manifest.json`, and a `posts/` folder of copy.

---

## Why this and not a hosted clipper?

| | Shorts Autopilot | Hosted clip SaaS |
|---|---|---|
| Runs in your environment | Yes | Usually no |
| Scriptable and schedulable | Yes | Varies |
| Extensible discovery providers | Yes | Usually closed |
| Setup required | Python + API keys | Account signup |
| Upload default | Private | Varies |

---

## Quickstart

> **Use it on content you own or are licensed to use.** The MIT license covers the code, not the media you process with it — see [docs/LEGAL.md](docs/LEGAL.md).

Requires **Python 3.10+**. ffmpeg is bundled (via `imageio-ffmpeg`) — you don't need a system install.

```bash
git clone https://github.com/gargvr/shorts-autopilot.git
cd shorts-autopilot
pip install -r requirements.txt

# 1. Secrets
cp .env.example .env          # then fill in the keys (see below)

# 2. Your channel
cp config.example.yaml channel.yaml   # then edit keywords / niche / post settings

# 3. See the plan (offline, no keys needed)
python clips_auto/plan.py --explain

# 4. Dry run (discovers a real source, makes nothing)
python clips_auto/plan.py --dry-run

# 5. For real — make clips, upload as private
python clips_auto/plan.py
```

### Keys you need

| Key | Used for | Required when |
|-----|----------|---------------|
| `YOUTUBE_API_KEY` | Discovery (finding source videos) | always |
| `OPENAI_API_KEY` | Transcribe + select moments | talking pipeline |
| `YOUTUBE_CLIENT_ID` / `YOUTUBE_CLIENT_SECRET` | Uploading to your channel | `post.mode: auto` |

`--explain` needs none of them. Full setup walkthrough in **[docs/SETUP.md](docs/SETUP.md)** and **[docs/YOUTUBE_AUTH.md](docs/YOUTUBE_AUTH.md)**.

---

## Run it inside Claude Cowork

This repo is built to run from [Claude Cowork](https://www.anthropic.com). Two ways:

**Conversational** — open the folder in Cowork and say *"run my channel"*. The bundled skill in `.claude/skills/run-channel/` teaches the agent the whole flow (configure, dry-run, run, upload).

**Hands-off (hourly)** — ask Cowork to create a scheduled task:

> "Every hour, run `python clips_auto/plan.py` in this folder and tell me what it posted."

Cowork runs the command on its schedule, and each hour the autopilot discovers a new source, clips it, and uploads. See **[docs/SCHEDULING.md](docs/SCHEDULING.md)** for cron / Windows Task Scheduler equivalents.

---

## Configure your channel

Everything is driven by `channel.yaml` (copy of `config.example.yaml`). The essentials:

```yaml
channel:
  niche: "tech"
  keywords: ["AI news", "new gadgets 2026", "tech explained"]   # what to clip

discovery:
  provider: "youtube_trending"   # youtube_trending | sports | seeds
  lookback_days: 12              # only clip sources newer than this

clips:
  pipeline: "auto"               # auto | talking | highlights
  max_per_source: 6

post:
  mode: "auto"                   # auto = upload · manual = write files only
  privacy: "private"             # private | unlisted | public
```

### Discovery providers — what to clip

| Provider | Picks | Good for |
|----------|-------|----------|
| `youtube_trending` | Most-viewed recent uploads matching your keywords | **Any niche** (default) |
| `sports` | The match that just finished → its star → reactions → previews (live fixtures from TheSportsDB, no key) | Football/soccer channels |
| `seeds` | Only the exact topics you list in `discovery.seeds` | Tight editorial control |

Drop a new file in `clips_auto/providers/` to add your own. See **[docs/PROVIDERS.md](docs/PROVIDERS.md)**.

---

## Useful commands

```bash
python clips_auto/plan.py --explain              # offline: config + topic plan
python clips_auto/plan.py --dry-run              # discover + show the pick, no work
python clips_auto/plan.py                         # full run, post per config
python clips_auto/plan.py --no-upload             # make clips, never upload
python clips_auto/plan.py --provider sports       # override the provider
python clips_auto/plan.py --max-clips 3
python clips_auto/plan.py --force-source          # ignore the ledger

python clips_auto/run_local.py --url <YT_URL>     # clip one specific video by hand
python clips_auto/upload_run.py --run <name>      # re-upload a run (dry by default; add --go)
```

---

## Cost per run (rough)

Downloading and all video processing happen locally and are free. The paid parts of the talking pipeline are OpenAI Whisper transcription (~$0.006 / source-minute) and a single gpt-4o moment-selection call (a few cents). A typical 8–12 minute source costs well under **$0.20** to turn into a batch of clips. Want it free? Switch transcription to the local `faster-whisper` path (see requirements). The `highlights` pipeline uses no APIs at all beyond discovery.

---

## Repo layout

```
clips_auto/            the autopilot (DB-free, runs anywhere)
  plan.py              ← the hourly orchestrator (start here)
  discover.py          YouTube Data API search
  run_local.py         talking pipeline: url → captioned 9:16 clips
  highlights.py        audio-peak highlight pipeline
  captions_ff.py       ffmpeg/libass kinetic captions
  make_post.py         titles / captions / hashtags
  upload_run.py        YouTube upload (private by default, dedup ledger)
  providers/           "what to clip": youtube_trending · sports · seeds
src/clips/             pure pipeline stages (fetch · transcribe · select · reframe)
.claude/               Claude Cowork skill + project guide
docs/                  setup, YouTube auth, providers, scheduling, troubleshooting, legal
config.example.yaml    copy to channel.yaml
.env.example           copy to .env
```

---

## Please read before you post publicly

This tool downloads and re-publishes other people's video. The MIT license covers **the code**, not the content you run through it. Reuploading clips of copyrighted videos can violate the YouTube Terms of Service and copyright law, even with attribution. Default privacy is `private` for exactly this reason.

Use it responsibly: clip sources you own or have permission to use, prefer Creative-Commons material, keep clips transformative, and know the rules where you live. Full discussion in **[docs/LEGAL.md](docs/LEGAL.md)**.

---

## Roadmap

Near-term direction — see [open issues](https://github.com/gargvr/shorts-autopilot/issues) for what's in motion:

- Local-first transcription as the default path (`faster-whisper`), keeping OpenAI as an option
- More discovery providers (RSS/podcast feeds, channel watchlists)
- Caption style presets configurable from `channel.yaml`
- A test suite around the ledgers and pipeline stages
- Export profiles for TikTok / Reels

---

## Contributing

Bug reports, provider ideas, and PRs are welcome — this project is young and small, scoped contributions land fast.

- Read **[CONTRIBUTING.md](CONTRIBUTING.md)** for setup and guidelines
- Grab a **[good first issue](https://github.com/gargvr/shorts-autopilot/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22)**
- Ask questions or show what you built in **[Discussions](https://github.com/gargvr/shorts-autopilot/discussions)**

---

## License

[MIT](LICENSE) © 2026 Himanshu Garg. No warranty. You are responsible for how you use it.
