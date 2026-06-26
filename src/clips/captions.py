"""
Stage 5 — burn kinetic captions (Remotion).

Takes a reframed 9:16 clip + its clip-local word timings and produces the final
postable reel: rolling, word-by-word highlighted captions burned over the clip,
with the original speaker audio preserved (the composition's OffthreadVideo
background carries it through the render).

Renders by shelling out to the isolated clip renderer
(remotion/src/clips/render-clip.ts) via `npx tsx`, mirroring how
src/render_pipeline.py invokes the Cast v2 renderer. The Remotion project's
node_modules must be present (it's committed); we fail loudly if not.

Output is forced to 30 fps (RENDER_FPS) even when the source clip is 60 fps.
The composition samples the OffthreadVideo background at this rate; viewers
can't tell the difference on phone screens, and IG/TikTok re-encode the
output anyway. Halves the frame count Remotion has to render → halves
render time. Combined with the renderer's concurrency: "100%" tweak in
remotion/src/clips/render-clip.ts, this is the perf/remotion-faster-captions
work that took 30 min → ~5 min for 3 clips.

cv2 is imported lazily (heavy dep) so this module import-checks without it.
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
from pathlib import Path

from src.clips.types import Word
from src.utils import PROJECT_ROOT

log = logging.getLogger(__name__)

# Target output fps. The source clip is typically 60 fps (YouTube) but rendering
# captions at 30 fps halves the frame count Remotion has to produce. Phones +
# IG/TT re-encode hide the difference. Don't drop below 30 — under that the
# kinetic per-word highlight feels jumpy.
RENDER_FPS = 30.0


def add_captions(
    clip_video: Path,
    words: list[Word],
    out_path: Path,
    *,
    width: int = 1080,
    height: int = 1920,
    headline: str = "",
) -> Path:
    """Burn kinetic captions onto a reframed clip. `words` are clip-local
    (seconds from clip start). Returns out_path.

    `headline` (optional) renders the Ad Studio "on-screen text" as an
    upper-third overlay; the clip extractor leaves it empty (captions only)."""
    # Probe purely for duration_ms — we render at RENDER_FPS regardless of
    # the source's native fps. OffthreadVideo handles the background sampling.
    source_fps, source_frames = _probe(clip_video)
    duration_ms = max(1.0, source_frames / source_fps * 1000.0)
    # Frame count at our output fps.
    duration_frames = max(1, int(round(duration_ms / 1000.0 * RENDER_FPS)))
    fps = RENDER_FPS

    word_props: list[dict] = []
    for w in words:
        token = w.text.strip()
        if not token:
            continue
        start_ms = max(0.0, w.start * 1000.0)
        end_ms = min(duration_ms, w.end * 1000.0)
        if end_ms <= start_ms:
            continue
        word_props.append({"word": token, "startMs": round(start_ms, 1), "endMs": round(end_ms, 1)})

    # The renderer references the background via staticFile() out of a public
    # dir; give it a tiny per-clip dir containing only this clip.
    pub = out_path.parent / f"{out_path.stem}_pub"
    pub.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(clip_video, pub / "bg.mp4")

    props = {
        "videoFile": "bg.mp4",
        "words": word_props,
        "fps": fps,
        "durationInFrames": duration_frames,
        "width": width,
        "height": height,
        "headline": (headline or "").strip(),
    }
    props_path = out_path.parent / f"{out_path.stem}_props.json"
    props_path.write_text(json.dumps(props), encoding="utf-8")

    _invoke_remotion(props_path, out_path, pub)
    if not out_path.exists():
        raise RuntimeError(f"Remotion produced no output at {out_path}")
    log.info("Captioned %s → %s (%d words)", clip_video.name, out_path.name, len(word_props))
    return out_path


def _probe(video: Path) -> tuple[float, int]:
    """Read fps + frame count from the clip (counting frames as a fallback if
    the container doesn't report a reliable count)."""
    import cv2

    cap = cv2.VideoCapture(str(video))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    if fps <= 1:
        fps = 30.0
    frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if frames <= 0:
        frames = 0
        while True:
            ok, _ = cap.read()
            if not ok:
                break
            frames += 1
    cap.release()
    return float(fps), int(frames)


def _invoke_remotion(props_path: Path, out_path: Path, public_dir: Path) -> None:
    remotion_root = PROJECT_ROOT / "remotion"
    if not (remotion_root / "package.json").exists():
        raise RuntimeError(f"Remotion project not found at {remotion_root}")
    if not (remotion_root / "node_modules").exists():
        raise RuntimeError(
            "remotion/node_modules missing. It's committed for CI; "
            "run `npm install --prefix remotion` if developing locally."
        )

    npx = shutil.which("npx") or "npx"
    cmd = [npx, "tsx", "src/clips/render-clip.ts", str(props_path), str(out_path), str(public_dir)]
    log.info("Remotion clip render: %s", " ".join(cmd))
    proc = subprocess.run(cmd, cwd=str(remotion_root), capture_output=True, text=True)
    if proc.returncode != 0:
        tail = (proc.stderr or "")[-1200:]
        raise RuntimeError(f"Remotion clip render failed ({proc.returncode}): {tail}")
