# Contributing to Shorts Autopilot

Thanks for your interest — this project is young, and contributions of every size help: bug reports, docs fixes, providers, tests, and features.

## Getting set up

```bash
git clone https://github.com/gargvr/shorts-autopilot.git
cd shorts-autopilot
pip install -r requirements.txt
python clips_auto/plan.py --explain   # offline smoke test, no API keys needed
```

If `--explain` prints a config summary and topic plan, your environment works. Full-pipeline work needs the keys described in [docs/SETUP.md](docs/SETUP.md).

Run the test suite with:

```bash
python -m pytest
```

## Where things live

- `clips_auto/plan.py` — the orchestrator; start reading here
- `clips_auto/providers/` — discovery providers (`youtube_trending` · `sports` · `seeds`)
- `src/clips/` — pure pipeline stages (fetch · transcribe · select · reframe)
- `docs/ARCHITECTURE.md` — the full design

## Adding a discovery provider

The most-wanted kind of contribution. Drop a module in `clips_auto/providers/` that exposes `topics_for(cfg, date) -> list[Topic]`, register it in `_PROVIDERS` in `clips_auto/providers/__init__.py`, and document it in [docs/PROVIDERS.md](docs/PROVIDERS.md).

## Guidelines

- Keep PRs small and focused. Open an issue first for anything substantial, so we can agree on the shape before you build it.
- Never commit secrets. `.env`, `channel.yaml`, and `clips_auto/.yt_token.json` are gitignored — leave them that way.
- Safety defaults are a feature, not an accident. Private uploads, `--dry-run`, and the dedup ledgers must remain the default behavior.
- Check your change with `--explain` and `--dry-run` before opening the PR.
- This tool is for content you own or are licensed to use. Contributions whose purpose is evading platform rules or copyright won't be merged — see [docs/LEGAL.md](docs/LEGAL.md).

## Questions

Open a [Discussion](https://github.com/gargvr/shorts-autopilot/discussions) — questions, setup notes, and demos of what you made are all welcome.
