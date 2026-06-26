"""
Checkpointed stage runner for sandboxes with a short per-command time budget.

run_local.py runs the whole pipeline in one process (the normal way to use
this on a real machine). In a sandbox where a command is killed after ~45s and
background processes don't survive, we instead drive the same stage functions
one at a time, pickling intermediate state between calls:

    python clips_auto/_step.py fetch --url <URL>     # -> state.pkl {media}
    python clips_auto/_step.py transcribe            # -> + {transcript}
    python clips_auto/_step.py select --max-clips 2  # -> + {moments}
    python clips_auto/_step.py render --i 0 --niche fifa
    python clips_auto/_step.py render --i 1 --niche fifa
    python clips_auto/_step.py finish                # -> manifest.json

State + outputs live in clips_auto/runs/current/. This module is a test/CI
harness only; on a normal machine use run_local.py.
"""
from __future__ import annotations

import argparse
import json
import logging
import pickle
import sys
import uuid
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
from clips_auto.run_local import _hashtags

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s")
log = logging.getLogger("step")

import os as _os
RUN = Path(__file__).resolve().parent / "runs" / _os.environ.get("CLIPS_AUTO_RUN", "current")
STATE = RUN / "state.pkl"


def _load() -> dict:
    return pickle.loads(STATE.read_bytes()) if STATE.exists() else {}


def _save(st: dict) -> None:
    RUN.mkdir(parents=True, exist_ok=True)
    STATE.write_bytes(pickle.dumps(st))


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("stage", choices=["fetch", "transcribe", "select", "render", "finish"])
    p.add_argument("--url")
    p.add_argument("--max-clips", type=int, default=2)
    p.add_argument("--target-length", default="short")
    p.add_argument("--i", type=int, default=0)
    p.add_argument("--niche", default="general")
    a = p.parse_args()
    st = _load()

    if a.stage == "fetch":
        st["job_id"] = st.get("job_id") or str(uuid.uuid4())
        st["url"] = a.url
        media = fetch_source(a.url, st["job_id"], source_type="youtube")
        st["media"] = media
        _save(st)
        log.info("fetched: %s (%.0fs, %dx%d)", media.title, media.duration_sec, media.width, media.height)

    elif a.stage == "transcribe":
        tr = transcribe(st["media"], conn=None)
        st["transcript"] = tr
        _save(st)
        log.info("transcribed: %d words", len(tr.words))

    elif a.stage == "select":
        moments = select_moments(st["transcript"], a.target_length, conn=None, max_clips=a.max_clips)
        st["moments"] = moments
        _save(st)
        for i, m in enumerate(moments):
            log.info("moment %d [score %d] %.0f-%.0fs  %s", i, m.score, m.start_sec, m.end_sec, m.title)

    elif a.stage == "render":
        media = st["media"]; tr = st["transcript"]; m = st["moments"][a.i]
        seg = RUN / f"_seg_{a.i:02d}.mp4"; vert = RUN / f"_vert_{a.i:02d}.mp4"
        final = RUN / f"clip_{a.i:02d}.mp4"; poster = RUN / f"clip_{a.i:02d}.jpg"
        cut_segment(media.video_path, m.start_sec, m.end_sec, seg)
        reframe_to_vertical(seg, vert)
        add_captions_ff(vert, slice_words(tr.words, m.start_sec, m.end_sec), final)
        grab_poster(final, poster)
        for _t in (seg, vert):
            try: _t.unlink(missing_ok=True)
            except OSError: pass
        st.setdefault("rendered", {})[str(a.i)] = {
            "rank": a.i, "file": final.name, "poster": poster.name,
            "title": m.title, "suggested_caption": m.caption,
            "hashtags": _hashtags(media.title, m.title, a.niche),
            "duration_sec": round(m.duration_sec, 1), "score": m.score,
            "signals": [{"label": s.label, "value": s.value} for s in m.signals],
            "rationale": m.rationale, "transcript_line": m.transcript_line,
            "source_url": st["url"], "source_title": media.title,
            "source_start_sec": round(m.start_sec, 1), "source_end_sec": round(m.end_sec, 1),
            "attribution": f'Clip from "{media.title}" — {st["url"]}',
        }
        _save(st)
        log.info("rendered clip %d -> %s (%.0fs)", a.i, final.name, m.duration_sec)

    elif a.stage == "finish":
        media = st["media"]
        clips = [st["rendered"][k] for k in sorted(st["rendered"], key=int)]
        (RUN / "manifest.json").write_text(json.dumps(
            {"source_url": st["url"], "source_title": media.title, "clips": clips}, indent=2), "utf-8")
        log.info("manifest written with %d clips", len(clips))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
