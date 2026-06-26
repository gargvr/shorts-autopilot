"""
plan.py — the hourly autopilot. ONE command turns your channel config into
fresh, posted Shorts. This is the file a scheduled task runs every hour.

What one run does:
  1. load channel.yaml (falls back to config.example.yaml)
  2. ask the configured discovery provider WHAT to clip right now -> ranked topics
        youtube_trending  (niche-agnostic default) | sports | seeds
  3. for each topic in priority order, search YouTube for a FRESH, on-topic,
     long-form source you have NOT already clipped (a JSON ledger dedupes
     across runs, so every hour picks something new)
  4. run the right pipeline on the first good source:
        talking / auto -> fetch -> transcribe -> select (gpt-4o picks the
                          strongest Hook/Hold/Shareability moments) -> reframe
                          to 9:16 -> burn kinetic captions   (run_local.py)
        highlights      -> detect the loudest crowd/commentary peaks (goals,
                          big moments) -> 9:16 blurred-pad render  (highlights.py)
  5. write ready-to-paste post text + a POST_GUIDE   (make_post.py)
  6. if post.mode == "auto", upload every clip to YouTube at post.privacy
     (DEFAULT: private) via upload_run.py
  7. record the source in the ledger so the next run moves on

Schedule it hourly (cron, Windows Task Scheduler, or a Claude Cowork scheduled
task) and the channel runs itself. See docs/SCHEDULING.md.

Usage:
    python clips_auto/plan.py --explain        # offline: print config + the topic plan
    python clips_auto/plan.py --dry-run        # discover + show the pick, do NO work
    python clips_auto/plan.py                   # make clips, post per config (private)
    python clips_auto/plan.py --no-upload       # make clips, never upload
    python clips_auto/plan.py --max-clips 3
    python clips_auto/plan.py --provider sports # override config.discovery.provider
    python clips_auto/plan.py --force-source    # ignore the ledger (may re-clip a source)

Needs (only for real runs): YOUTUBE_API_KEY (discovery), OPENAI_API_KEY
(transcribe + select). Uploading additionally needs YOUTUBE_CLIENT_ID /
YOUTUBE_CLIENT_SECRET. `--explain` needs none of these.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import logging
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

# Light imports only at module load (keeps --explain dependency-free except PyYAML).
from clips_auto.config import load_config
from clips_auto.providers import get_provider

log = logging.getLogger("clips_auto.plan")

STATE_DIR = Path(__file__).resolve().parent / "state"
LEDGER = STATE_DIR / "seen_sources.json"


# --------------------------------------------------------------------------- ledger
def _load_ledger() -> dict:
    if LEDGER.exists():
        try:
            return json.loads(LEDGER.read_text("utf-8"))
        except json.JSONDecodeError:
            log.warning("ledger %s was corrupt; starting fresh", LEDGER)
    return {}


def _remember(ledger: dict, video_id: str, **fields) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    ledger[video_id] = {"clipped_at": _dt.datetime.now().isoformat(timespec="seconds"), **fields}
    LEDGER.write_text(json.dumps(ledger, indent=2), "utf-8")


# --------------------------------------------------------------------------- discovery
def _published_after(lookback_days: int) -> str:
    cutoff = _dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=max(1, lookback_days))
    return cutoff.strftime("%Y-%m-%dT%H:%M:%SZ")


def _passes_gate(title: str, must_include: list[str]) -> bool:
    """A candidate is on-topic if EVERY must_include phrase appears in its title.
    Empty must_include = trust keyword + recency (no title gate)."""
    if not must_include:
        return True
    t = (title or "").lower()
    return all(str(w).lower() in t for w in must_include)


def discover_source(cfg: dict, topics: list[dict], ledger: dict, *, force: bool) -> "tuple[dict, dict] | None":
    """Walk topics in priority order; return (topic, candidate) for the first
    fresh, on-topic, not-yet-clipped source. Network call per topic."""
    from clips_auto.discover import search  # lazy: needs python-dotenv

    disc = cfg["discovery"]
    region = cfg["channel"].get("region", "US")
    after = _published_after(disc.get("lookback_days", 12))
    per_topic = int(disc.get("per_topic", 6))

    for topic in topics:
        log.info("topic: [%s] %r", topic["kind"], topic["query"])
        try:
            cands = search(
                topic["query"],
                max_results=per_topic,
                min_sec=topic.get("min_sec", disc["min_source_sec"]),
                max_sec=topic.get("max_sec", disc["max_source_sec"]),
                order="viewCount",
                region=region,
                published_after=after,
            )
        except Exception as exc:  # one bad topic shouldn't kill the run
            log.warning("  discovery failed for %r: %s", topic["query"], exc)
            continue

        for c in cands:
            if not _passes_gate(c["title"], topic.get("must_include", [])):
                continue
            if not force and c["video_id"] in ledger:
                log.info("  skip (already clipped): %s", c["title"][:60])
                continue
            log.info("  -> PICK %s (%s views) %s", c["title"][:60], f"{c['views']:,}", c["url"])
            return topic, c
        log.info("  no fresh on-topic source for this topic")
    return None


# --------------------------------------------------------------------------- pipelines
def _pipeline_for(cfg_pipeline: str, topic_kind: str) -> str:
    """Resolve config 'auto' to a concrete pipeline using the topic kind."""
    if cfg_pipeline in ("talking", "highlights"):
        return cfg_pipeline
    # auto: sports 'highlights' topics use the audio-peak renderer; everything
    # else (interviews, trending talking-head, reactions, previews) uses speech.
    return "highlights" if topic_kind == "highlights" else "talking"


def _run_talking(url: str, niche: str, max_clips: int) -> Path:
    """Speech pipeline -> captioned 9:16 clips + manifest. Returns the run dir."""
    from clips_auto.run_local import run  # lazy: pulls openai/instructor/yt-dlp
    return run(
        url=url, query="", niche=niche, max_clips=max_clips,
        target_length="auto", min_sec=120, max_sec=900,
    )


def _run_highlights(url: str, title: str, max_clips: int, music_bed: str) -> Path:
    """Audio-peak highlight pipeline -> 9:16 blurred-pad clips + manifest."""
    import uuid
    from datetime import datetime

    from src.clips.fetch import fetch_source
    from clips_auto import highlights as hl

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = Path(__file__).resolve().parent / "runs" / stamp
    run_dir.mkdir(parents=True, exist_ok=True)

    media = fetch_source(url, str(uuid.uuid4()), source_type="youtube")
    moments = hl.detect_moments(Path(media.audio_path), float(media.duration_sec), max_clips=max_clips)
    if not moments:
        raise RuntimeError("No high-energy highlight moments detected in this source.")

    clips = []
    for i, m in enumerate(moments):
        out = run_dir / f"goal_{i:02d}.mp4"
        hl.render_clip(Path(media.video_path), m["start"], m["end"], out,
                       title=title, music=(music_bed or None))
        clips.append({
            "rank": i, "file": out.name, "title": title or media.title,
            "duration_sec": round(m["end"] - m["start"], 1), "score": m["score"],
            "source_url": url, "source_title": media.title,
            "attribution": f'Clip from "{media.title}" — {url}',
        })
    (run_dir / "manifest.json").write_text(json.dumps(
        {"source_url": url, "source_title": media.title, "type": "highlights", "clips": clips},
        indent=2), "utf-8")
    return run_dir


# --------------------------------------------------------------------------- orchestration
def run_once(cfg: dict, *, dry_run: bool, max_clips: int, force_source: bool,
             do_upload: bool, privacy: str) -> int:
    provider = get_provider(cfg["discovery"]["provider"])
    topics = provider(cfg)
    if not topics:
        log.error("Provider %r produced no topics — check your config (channel.keywords / "
                  "discovery.seeds / discovery.sports).", cfg["discovery"]["provider"])
        return 2

    ledger = _load_ledger()
    picked = discover_source(cfg, topics, ledger, force=force_source)
    if not picked:
        log.info("Nothing fresh to clip right now. Try widening discovery.lookback_days or "
                 "adding keywords. (Already-clipped sources are skipped.)")
        return 0
    topic, cand = picked

    if dry_run:
        print(json.dumps({"would_clip": cand, "via_topic": topic,
                          "pipeline": _pipeline_for(cfg["clips"]["pipeline"], topic["kind"]),
                          "post_mode": cfg["post"]["mode"], "privacy": privacy}, indent=2))
        return 0

    pipeline = _pipeline_for(cfg["clips"]["pipeline"], topic["kind"])
    log.info("Running %r pipeline on the picked source ...", pipeline)
    if pipeline == "highlights":
        run_dir = _run_highlights(cand["url"], topic["match"], max_clips, cfg["clips"].get("music_bed", ""))
    else:
        run_dir = _run_talking(cand["url"], cfg["channel"].get("niche", "general"), max_clips)

    # post text for every clip
    try:
        from clips_auto.make_post import build as build_posts
        build_posts(run_dir.name, topic=cfg["channel"].get("niche", "football"))
    except Exception as exc:
        log.warning("post-text generation skipped: %s", exc)

    _remember(ledger, cand["video_id"], title=cand["title"], url=cand["url"],
              topic=topic["query"], pipeline=pipeline, run=run_dir.name)
    log.info("Clips ready in %s", run_dir)

    # upload
    if do_upload and cfg["post"]["mode"] == "auto":
        from clips_auto.upload_run import upload_all
        log.info("Uploading to YouTube (privacy=%s) ...", privacy)
        upload_all(run_dir, privacy=privacy, go=True)
    else:
        why = "post.mode=manual" if cfg["post"]["mode"] != "auto" else "--no-upload"
        log.info("Not uploading (%s). Clips + post text are in %s", why, run_dir)
    return 0


def _explain(cfg: dict) -> int:
    """Offline: show exactly what this config will try to do. No network."""
    provider = get_provider(cfg["discovery"]["provider"])
    topics = provider(cfg)
    print(f"Channel : {cfg['channel'].get('name')}  (niche: {cfg['channel'].get('niche')})")
    print(f"Config  : {cfg.get('_config_path')}")
    print(f"Provider: {cfg['discovery']['provider']}   lookback={cfg['discovery']['lookback_days']}d   "
          f"source={cfg['discovery']['min_source_sec']}-{cfg['discovery']['max_source_sec']}s")
    print(f"Clips   : pipeline={cfg['clips']['pipeline']}  max_per_source={cfg['clips']['max_per_source']}")
    print(f"Post    : mode={cfg['post']['mode']}  privacy={cfg['post']['privacy']}  "
          f"category={cfg['post']['category_id']}")
    print(f"\nTopic plan ({len(topics)}), tried in this order until a fresh source is found:")
    for i, t in enumerate(topics):
        gate = f"  title must include {t['must_include']}" if t.get("must_include") else ""
        print(f"  {i + 1:>2}. [{t['kind']}] {t['query']}   ({t['min_sec']}-{t['max_sec']}s){gate}")
    seen = _load_ledger()
    print(f"\nLedger  : {len(seen)} source(s) already clipped "
          f"({'none yet' if not seen else 'most recent: ' + max(seen.values(), key=lambda v: v.get('clipped_at',''))['title'][:50]})")
    return 0


def _parse_args(argv: "list[str] | None" = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Shorts Autopilot — one hourly run", formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--config", help="path to a channel config (default: auto-resolve)")
    p.add_argument("--provider", help="override discovery.provider (youtube_trending|sports|seeds)")
    p.add_argument("--explain", action="store_true", help="offline: print config + topic plan, do nothing")
    p.add_argument("--dry-run", action="store_true", help="discover and show the pick, but do no work")
    p.add_argument("--max-clips", type=int, default=None, help="override clips.max_per_source")
    p.add_argument("--no-upload", action="store_true", help="make clips but never upload")
    p.add_argument("--privacy", choices=["private", "unlisted", "public"], default=None,
                   help="override post.privacy for this run")
    p.add_argument("--force-source", action="store_true", help="ignore the ledger (may re-clip a source)")
    return p.parse_args(argv)


def main(argv: "list[str] | None" = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    a = _parse_args(argv)
    cfg = load_config(a.config)
    if a.provider:
        cfg["discovery"]["provider"] = a.provider
    max_clips = a.max_clips if a.max_clips is not None else int(cfg["clips"]["max_per_source"])
    privacy = a.privacy or cfg["post"]["privacy"]

    if a.explain:
        return _explain(cfg)
    return run_once(cfg, dry_run=a.dry_run, max_clips=max_clips,
                    force_source=a.force_source, do_upload=not a.no_upload, privacy=privacy)


if __name__ == "__main__":
    raise SystemExit(main())
