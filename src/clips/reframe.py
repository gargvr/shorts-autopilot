"""
Stage 4 — reframe to vertical 9:16 with active-speaker tracking.

This is NOT a static center crop. For each short selected segment we:
  1. analyse the speaker path — per sampled frame, find faces (mediapipe
     FaceMesh), score each by mouth-openness (a visual speaking cue) and
     prominence, and follow the most-active face's centre over time;
  2. render — crop the largest 9:16 window that follows that smoothed,
     slew-limited centre, resize to 1080×1920, and mux the ORIGINAL audio
     straight back (we never re-voice the speaker).

Runs on the CPU runner because it only ever processes the handful of *short*
selected clips, never the full source. The work is isolated behind
`reframe_to_vertical(segment) -> vertical`, so a heavier trained ASD model
(e.g. Light-ASD on a GPU via Modal/Replicate) can later replace `_speaker_path`
alone without touching callers or the render path.

Degrades gracefully: if mediapipe is unavailable or finds no faces, it falls
back to a stable centre crop. OpenCV is required (it does the actual cropping);
all heavy imports are lazy so this module import-checks without them installed.
"""

from __future__ import annotations

import logging
import subprocess
import threading
from pathlib import Path

from src.clips.ffmpeg import ffmpeg_exe, run_ffmpeg

log = logging.getLogger(__name__)

TARGET_W = 1080
TARGET_H = 1920

# FaceMesh lip landmark indices (inner top/bottom, mouth corners).
_LIP_TOP, _LIP_BOTTOM, _MOUTH_L, _MOUTH_R = 13, 14, 61, 291

_ANALYSIS_FPS = 6.0   # sample rate for the speaker analysis pass
_EMA_ALPHA = 0.15     # crop-centre smoothing (lower = smoother / lazier pan)
_MAX_SLEW_FRAC = 0.04 # max centre move per frame, as a fraction of frame width


# -----------------------------------------------------------------------------
# Segment cutting + poster (thin ffmpeg wrappers)
# -----------------------------------------------------------------------------

def cut_segment(source_path: Path, start_sec: float, end_sec: float, out_path: Path) -> Path:
    """Cut [start, end] from the source, re-encoding for frame-accurate edges.
    Keeps the original audio."""
    dur = max(0.0, end_sec - start_sec)
    run_ffmpeg(
        [
            "-ss", f"{start_sec:.3f}",
            "-i", str(source_path),
            "-t", f"{dur:.3f}",
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            str(out_path),
        ],
        what="cut segment",
    )
    return out_path


def grab_poster(video_path: Path, out_path: Path, at_sec: float = 0.8) -> Path:
    """Grab a single still as the clip's poster image."""
    run_ffmpeg(
        ["-ss", f"{at_sec:.2f}", "-i", str(video_path), "-frames:v", "1", "-q:v", "3", str(out_path)],
        what="poster frame",
    )
    return out_path


# -----------------------------------------------------------------------------
# Public reframe entry point
# -----------------------------------------------------------------------------

def reframe_to_vertical(
    segment_path: Path,
    out_path: Path,
    *,
    target_w: int = TARGET_W,
    target_h: int = TARGET_H,
) -> Path:
    """Reframe a (already-cut) segment to a vertical, speaker-following clip."""
    times, cxs, cys = _speaker_path(segment_path)
    _render_vertical(segment_path, out_path, times, cxs, cys, target_w, target_h)
    log.info("Reframed %s → %s (%d path samples)", segment_path.name, out_path.name, len(times))
    return out_path


# -----------------------------------------------------------------------------
# Pass 1 — analyse the active-speaker centre path
# -----------------------------------------------------------------------------

def _speaker_path(segment_path: Path) -> tuple[list[float], list[float], list[float]]:
    """Return (times, centre_x, centre_y) samples for the active speaker.

    Empty lists mean "no face signal" → the renderer holds a centre crop."""
    import os
    import cv2  # hard requirement for any reframe

    # Operator escape hatch: skip the (slow + occasionally-hangs-on-CPU)
    # mediapipe analysis pass entirely. Renderer falls back to a static centre
    # crop, which is perfectly acceptable for talking-head sources where the
    # speaker stays roughly centred. Useful for local smoke tests + CI runs
    # where speed matters more than active-speaker tracking precision.
    if os.environ.get("CLIPS_SKIP_FACE_DETECTION", "").strip() in ("1", "true", "yes"):
        log.info("CLIPS_SKIP_FACE_DETECTION set — skipping mediapipe, using centre crop.")
        return [], [], []

    try:
        import mediapipe as mp
        # mediapipe 0.10.30+ removed the legacy `solutions` namespace in favour
        # of the new `tasks` API. Bind here so wrong-API installs surface as a
        # fall-back to centre crop, not a mid-render crash.
        mp_face_mesh = mp.solutions.face_mesh
    except (ImportError, AttributeError) as exc:
        log.warning(
            "mediapipe unavailable or wrong API (%s) — falling back to centre crop. "
            "Pin mediapipe to <0.10.30 in requirements-clips.txt to use active-speaker tracking.",
            exc,
        )
        return [], [], []

    cap = cv2.VideoCapture(str(segment_path))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    if fps <= 1:
        fps = 30.0
    step = max(1, int(round(fps / _ANALYSIS_FPS)))

    times: list[float] = []
    cxs: list[float] = []
    cys: list[float] = []
    last_cx: float | None = None
    last_cy: float | None = None
    with mp_face_mesh.FaceMesh(
        static_image_mode=False,
        max_num_faces=5,
        refine_landmarks=False,
        min_detection_confidence=0.5,
        min_tracking_confidence=0.5,
    ) as mesh:
        f = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if f % step == 0:
                h, w = frame.shape[:2]
                faces = _faces_from(mesh.process(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)), w, h)
                cx, cy = _pick_speaker(faces)
                if cx is None:
                    cx = last_cx if last_cx is not None else w / 2
                    cy = last_cy if last_cy is not None else h / 2
                times.append(f / fps)
                cxs.append(cx)
                cys.append(cy)
                last_cx, last_cy = cx, cy
            f += 1
    cap.release()
    return times, cxs, cys


def _faces_from(result, w: int, h: int) -> list[tuple[float, float, float, float]]:
    """Extract (centre_x, centre_y, mouth_aspect_ratio, area) per detected face."""
    faces: list[tuple[float, float, float, float]] = []
    landmark_sets = getattr(result, "multi_face_landmarks", None)
    if not landmark_sets:
        return faces
    for fl in landmark_sets:
        lm = fl.landmark
        xs = [p.x for p in lm]
        ys = [p.y for p in lm]
        cx = (min(xs) + max(xs)) / 2 * w
        cy = (min(ys) + max(ys)) / 2 * h
        area = (max(xs) - min(xs)) * w * (max(ys) - min(ys)) * h

        def px(i: int) -> tuple[float, float]:
            return lm[i].x * w, lm[i].y * h

        tx, ty = px(_LIP_TOP)
        bx, by = px(_LIP_BOTTOM)
        lx, ly = px(_MOUTH_L)
        rx, ry = px(_MOUTH_R)
        v_gap = ((tx - bx) ** 2 + (ty - by) ** 2) ** 0.5
        h_gap = ((lx - rx) ** 2 + (ly - ry) ** 2) ** 0.5 + 1e-6
        faces.append((cx, cy, v_gap / h_gap, area))
    return faces


def _pick_speaker(
    faces: list[tuple[float, float, float, float]],
) -> tuple[float | None, float | None]:
    """Pick the active speaker's centre: the most mouth-open, prominent face.

    Mouth-openness is the visual speaking cue; prominence (face area) breaks
    ties toward the main subject. With heavy EMA smoothing downstream this is a
    stable, dependency-light stand-in for a trained active-speaker detector."""
    if not faces:
        return None, None
    if len(faces) == 1:
        return faces[0][0], faces[0][1]
    max_area = max(f[3] for f in faces) or 1.0
    best_center: tuple[float, float] | None = None
    best_score = -1.0
    for cx, cy, mar, area in faces:
        score = 0.7 * min(mar / 0.6, 1.0) + 0.3 * (area / max_area)
        if score > best_score:
            best_score = score
            best_center = (cx, cy)
    return best_center if best_center else (None, None)


# -----------------------------------------------------------------------------
# Pass 2 — render the vertical crop, mux original audio
# -----------------------------------------------------------------------------

def _crop_dims(w: int, h: int, target_w: int, target_h: int) -> tuple[int, int]:
    """Largest target-aspect window that fits the source, even dimensions."""
    target_ratio = target_w / target_h
    if w / h > target_ratio:
        crop_h, crop_w = h, int(round(h * target_ratio))
    else:
        crop_w, crop_h = w, int(round(w / target_ratio))
    crop_w = min(crop_w, w) - (min(crop_w, w) % 2)
    crop_h = min(crop_h, h) - (min(crop_h, h) % 2)
    return crop_w, crop_h


def _static_crop_ffmpeg(
    segment_path: Path,
    out_path: Path,
    target_w: int,
    target_h: int,
) -> None:
    """Fast path: pure ffmpeg crop+scale, no Python pipe, no deadlock risk.

    Used when the speaker-analysis pass returned no path (mediapipe absent,
    CLIPS_SKIP_FACE_DETECTION set, or no faces found). Centre-crops the largest
    9:16 window from the source and scales it to target dimensions.
    """
    import cv2  # fast metadata probe — already a dep via opencv-contrib-python

    cap = cv2.VideoCapture(str(segment_path))
    src_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    src_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    cap.release()
    if src_w <= 0 or src_h <= 0:
        raise RuntimeError(f"Could not probe dimensions of {segment_path}")

    crop_w, crop_h = _crop_dims(src_w, src_h, target_w, target_h)
    # `crop=w:h:x:y` — omitting x/y defaults to centre.
    vf = f"crop={crop_w}:{crop_h},scale={target_w}:{target_h}:flags=lanczos"
    run_ffmpeg(
        [
            "-i", str(segment_path),
            "-vf", vf,
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", "-shortest",
            str(out_path),
        ],
        what="static-crop reframe",
    )


def _render_vertical(
    segment_path: Path,
    out_path: Path,
    times: list[float],
    cxs: list[float],
    cys: list[float],
    target_w: int,
    target_h: int,
) -> None:
    # Fast path: no speaker signal → bypass cv2/Python entirely. Pure ffmpeg
    # one-shot avoids the stdin/stderr PIPE deadlock that bit us on Windows.
    if not times:
        log.info("No speaker path — using ffmpeg static centre crop (fast path).")
        _static_crop_ffmpeg(segment_path, out_path, target_w, target_h)
        return

    import cv2
    import numpy as np

    cap = cv2.VideoCapture(str(segment_path))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    if fps <= 1:
        fps = 30.0

    ok, frame = cap.read()
    if not ok:
        cap.release()
        raise RuntimeError(f"Segment has no readable frames: {segment_path}")
    h, w = frame.shape[:2]
    crop_w, crop_h = _crop_dims(w, h, target_w, target_h)
    max_slew = _MAX_SLEW_FRAC * w

    t_arr = np.asarray(times)
    cx_arr = np.asarray(cxs)
    cy_arr = np.asarray(cys)

    # `-loglevel error` keeps stderr quiet during normal runs; the background
    # drain thread guarantees the stderr pipe never fills even if ffmpeg ends up
    # chatty (defensive against future flag changes).
    proc = subprocess.Popen(
        [
            ffmpeg_exe(), "-y", "-loglevel", "error",
            "-f", "rawvideo", "-pix_fmt", "bgr24",
            "-s", f"{target_w}x{target_h}", "-r", f"{fps:.5f}", "-i", "pipe:0",
            "-i", str(segment_path),
            "-map", "0:v:0", "-map", "1:a:0?",
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", "-shortest",
            str(out_path),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    assert proc.stdin is not None
    assert proc.stderr is not None

    # Drain stderr in a background thread to prevent pipe-buffer-fill deadlock.
    # Without this, ffmpeg blocks on stderr write → stops reading stdin →
    # proc.stdin.write() blocks forever. Classic subprocess gotcha on Windows
    # where pipe buffers are typically only 4-64 KB.
    stderr_chunks: list[bytes] = []
    def _drain() -> None:
        try:
            for chunk in iter(lambda: proc.stderr.read(4096), b""):
                if not chunk:
                    break
                stderr_chunks.append(chunk)
        except Exception:
            pass
    drain_thread = threading.Thread(target=_drain, daemon=True)
    drain_thread.start()

    ema_cx: float | None = None
    ema_cy: float | None = None
    f = 0
    try:
        while True:
            t = f / fps
            cx = float(np.interp(t, t_arr, cx_arr))
            cy = float(np.interp(t, t_arr, cy_arr))

            if ema_cx is None:
                ema_cx, ema_cy = cx, cy
            else:
                target_cx = _EMA_ALPHA * cx + (1 - _EMA_ALPHA) * ema_cx
                target_cy = _EMA_ALPHA * cy + (1 - _EMA_ALPHA) * ema_cy
                # slew-limit the horizontal pan so a fast speaker switch glides
                # across rather than jumping
                dx = max(-max_slew, min(max_slew, target_cx - ema_cx))
                ema_cx += dx
                ema_cy = target_cy
            # clamp crop window inside the frame
            x0 = int(round(ema_cx - crop_w / 2))
            y0 = int(round(ema_cy - crop_h / 2))
            x0 = max(0, min(w - crop_w, x0))
            y0 = max(0, min(h - crop_h, y0))

            roi = frame[y0 : y0 + crop_h, x0 : x0 + crop_w]
            out = cv2.resize(roi, (target_w, target_h), interpolation=cv2.INTER_AREA)
            proc.stdin.write(out.tobytes())

            f += 1
            ok, frame = cap.read()
            if not ok:
                break
    finally:
        cap.release()
        try:
            proc.stdin.close()
        except BrokenPipeError:
            pass

    rc = proc.wait()
    drain_thread.join(timeout=5)
    err = b"".join(stderr_chunks)
    if rc != 0:
        raise RuntimeError(
            f"ffmpeg reframe encode failed ({rc}): {err[-800:].decode(errors='ignore')}"
        )
