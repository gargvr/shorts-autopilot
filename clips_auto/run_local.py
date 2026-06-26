"""
run_local — topic/URL -> finished, postable 9:16 captioned Shorts.

A local, DB-free orchestrator that reuses the real pipeline stages
(src/clips/*) but swaps the Remotion caption step for the libass burner in
captions_ff.py and writes plain files instead of Supabase rows.

    discover (optional) -> fetch -> transcribe -> select -> reframe
                        -> caption (ffmpeg/libass) -> poster -> manifest

Usage:
    # auto-pick the top talking-head source for a query, make 2 clips:
    python clips_auto/run_local.py --query "FIFA interview" --max-clips 2

    # or point it at a specific video:
    python clips_auto/run_local.py --url https://youtu.be/XXXX --max-clips 2

Output: clips_auto/runs/<timestamp>/clip_NN.mp4 + clip_NN.jpg + manifest.json
Requires: OPENAI_API_KEY (transcribe+select), YOUTUBE_API_KEY (only for --query).
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import sys
import uuid
from datetime import datetime
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from dotenv import load_dotenv

load_dotenv(_ROOT / ".env")

from src.clips.fetch import fetch_source
from src.clips.reframe import cut_segment, grab_poster, reframe_to_vertical
from src.clips.select import select_moments
from src.clips.transcribe import transcribe
from src.clips.types import slice_words

from clips_auto.captions_ff import add_captions_ff
from clips_auto.discover import search

log = logging.getLogger("clips_auto.run_local")

RUNS_DIR = Path(__file__).resolve().parent / "runs"
_STOPWORDS = {"the", "and", "for", "with", "their", "they", "from", "that", "this",
              "your", "you", "are", "was", "his", "her", "him", "she", "what",
              "react", "reaction", "reacts", "full", "video", "official"}


def _slug(text: str, n: int = 40) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return s[:n] or "clip"


def _hashtags(source_title: str, moment_title: str, niche: str) -> list[str]:
    """Cheap, deterministic hashtag set: niche seeds + salient title words."""
    seeds = {
        "fifa": ["#FIFA", "#football", "#soccer", "#shorts", "#footballshorts"],
    }.get(niche.lower(), [f"#{_slug(niche, 20).replace('-', '')}", "#shorts"])
    words = re.findall(r"[A-Za-z]{4,}", f"{source_title} {moment_title}")
    extra = []
    for w in words:
        wl = w.lower()
        if wl in _STOPWORDS or wl in {"fifa", "football", "soccer"}:
            continue
        tag = "#" + wl
        if tag not in extra:
            extra.append(tag)
        if len(extra) >= 3:
            break
    out = []
    for t in seeds + extra:
        if t not in out:
            out.append(t)
    return out[:8]


def run(
    *,
    url: str | None,
    query: str,
    niche: str,
    max_clips: int,
    target_length: str,
    min_sec: int,
    max_sec: int,
) -> Path:
    # 0. pick a source -------------------------------------------------------
    source = None
    if not url:
        log.info("Discovering source videos for %r ...", query)
        cands = search(query, max_results=8, min_sec=min_sec, max_sec=max_sec)
        if not cands:
            raise RuntimeError(f"No source candidates found for query {query!r}.")
        source = cands[0]
        url = source["url"]
        log.info("Picked: %s (%s views) %s", source["title"], f"{source['views']:,}", url)

    job_id = str(uuid.uuid4())
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = RUNS_DIR / stamp
    run_dir.mkdir(parents=True, exist_ok=True)

    # 1. fetch ---------------------------------------------------------------
    log.info("Fetching source ...")
    media = fetch_source(url, job_id, source_type="youtube")
    src_title = media.title or (source or {}).get("title", "")

    # 2. transcribe ----------------------------------------------------------
    log.info("Transcribing (Whisper) ...")
    transcript = transcribe(media, conn=None)
    if not transcript.words:
        raise RuntimeError("Transcription produced no words — source may have no speech.")

    # 3. select --------------------------------------------------------------
    log.info("Selecting strongest moments (gpt-4o) ...")
    moments = select_moments(transcript, target_length, conn=None, max_clips=max_clips)
    if not moments:
        raise RuntimeError("No suitable moments were found in this source.")

    # 4-6. reframe -> caption -> poster, per moment --------------------------
    manifest: list[dict] = []
    rank = 0
    for i, m in enumerate(moments[:max_clips]):
        try:
            seg = run_dir / f"_seg_{i:02d}.mp4"
            vert = run_dir / f"_vert_{i:02d}.mp4"
            final = run_dir / f"clip_{rank:02d}.mp4"
            poster = run_dir / f"clip_{rank:02d}.jpg"

            cut_segment(media.video_path, m.start_sec, m.end_sec, seg)
            reframe_to_vertical(seg, vert)
            words = slice_words(transcript.words, m.start_sec, m.end_sec)
            add_captions_ff(vert, words, final)
            grab_poster(final, poster)

            manifest.append({
                "rank": rank,
                "file": final.name,
                "poster": poster.name,
                "title": m.title,
                "suggested_caption": m.caption,
                "hashtags": _hashtags(src_title, m.title, niche),
                "duration_sec": round(m.duration_sec, 1),
                "score": m.score,
                "signals": [{"label": s.label, "value": s.value} for s in m.signals],
                "rationale": m.rationale,
                "transcript_line": m.transcript_line,
                "source_url": url,
                "source_title": src_title,
                "source_start_sec": round(m.start_sec, 1),
                "source_end_sec": round(m.end_sec, 1),
                "attribution": f'Clip from "{src_title}" — {url}',
            })
            log.info("clip %d done: %s (%.0fs)", rank, m.title, m.duration_sec)
            rank += 1
        except Exception as exc:  # skip one bad moment, keep the batch
            log.warning("moment %d (%r) failed, skipping: %s", i, m.title, exc)

    # clean intermediates so the run dir only holds deliverables
    for p in run_dir.glob("_*.mp4"):
        p.unlink(missing_ok=True)
    for p in run_dir.glob("*_pub"):
        pass

    if not manifest:
        raise RuntimeError("Every selected moment failed to render.")

    (run_dir / "manifest.json").write_text(
        json.dumps({"source_url": url, "source_title": src_title,
                    "generated_at": stamp, "clips": manifest}, indent=2),
        encoding="utf-8",
    )
    log.info("Wrote %d clips + manifest -> %s", len(manifest), run_dir)
    return run_dir


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Topic/URL -> postable 9:16 captioned Shorts")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--url", default=None, help="explicit YouTube URL (skips discovery)")
    g.add_argument("--query", default="interview", help="discovery query when --url is omitted")
    p.add_argument("--niche", default="general", help="seeds the hashtag set")
    p.add_argument("--max-clips", type=int, default=2)
    p.add_argument("--target-length", default="auto", choices=["auto", "short", "medium", "long"])
    p.add_argument("--min-sec", type=int, default=180, help="discovery: min source duration")
    p.add_argument("--max-sec", type=int, default=900, help="discovery: max source duration")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    a = _parse_args(argv)
    run_dir = run(url=a.url, query=a.query, niche=a.niche, max_clips=a.max_clips,
                  target_length=a.target_length, min_sec=a.min_sec, max_sec=a.max_sec)
    print(str(run_dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
