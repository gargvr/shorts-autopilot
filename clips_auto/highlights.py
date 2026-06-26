"""
highlights — goals / penalty Shorts from match-highlight videos.

A *different* content type from the speech pipeline: a goal isn't a talking
moment and there's no single face to track. So instead of transcribe→select→
speaker-reframe, this module:

  detect  — find the loudest sustained crowd/commentary spikes in the audio
            (a scored goal/penalty = a big roar). Heuristic, no ML, no API.
  render  — cut ~12s around a moment and frame it 9:16 as a "blurred full-pitch
            pad": the whole 16:9 frame centered over a blurred, zoomed copy of
            itself, so nothing important is cropped. Original commentary kept.
            Optional top hook banner (libass).

Reuses the already-fetched media in runs/<CLIPS_AUTO_RUN>/state.pkl (run
`_step.py fetch --url ...` first). Additive — touches no existing code.

    CLIPS_AUTO_RUN=goals python clips_auto/highlights.py detect --max-clips 4
    CLIPS_AUTO_RUN=goals python clips_auto/highlights.py render --i 0 --title "USA vs GERMANY"
"""
from __future__ import annotations

import argparse
import json
import os
import pickle
import subprocess
import sys
from pathlib import Path

import imageio_ffmpeg
import numpy as np

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

RUN = Path(__file__).resolve().parent / "runs" / os.environ.get("CLIPS_AUTO_RUN", "goals")
STATE = RUN / "state.pkl"
FF = imageio_ffmpeg.get_ffmpeg_exe()


def _load() -> dict:
    return pickle.loads(STATE.read_bytes())


def _save(st: dict) -> None:
    STATE.write_bytes(pickle.dumps(st))


# ---------------------------------------------------------------------------
# detect — audio-energy "hype" moments
# ---------------------------------------------------------------------------

def _energy_envelope(audio_path: Path, sr: int = 8000, win: float = 0.5) -> np.ndarray:
    """RMS energy per `win` seconds (decode mono PCM via ffmpeg)."""
    out = subprocess.run(
        [FF, "-i", str(audio_path), "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"],
        capture_output=True, check=True,
    ).stdout
    x = np.frombuffer(out, dtype=np.int16).astype(np.float32) / 32768.0
    n = int(sr * win)
    if n <= 0 or x.size < n:
        return np.array([])
    frames = x[: x.size - (x.size % n)].reshape(-1, n)
    return np.sqrt((frames ** 2).mean(axis=1) + 1e-9)


def detect_moments(audio_path: Path, duration: float, *, max_clips: int = 4,
                   win: float = 0.5, smooth_s: float = 3.0, min_gap_s: float = 20.0,
                   pre: float = 7.0, post: float = 5.0) -> list[dict]:
    """Return up to max_clips {start,end,score,peak_sec} around the biggest
    sustained loudness peaks (goals / penalties / big chances)."""
    env = _energy_envelope(audio_path, win=win)
    if env.size == 0:
        return []
    k = max(1, int(round(smooth_s / win)))
    kernel = np.ones(k) / k
    sm = np.convolve(env, kernel, mode="same")  # celebration-length smoothing

    # candidates = local prominence above a high percentile
    thr = np.percentile(sm, 90)
    order = np.argsort(sm)[::-1]
    chosen: list[int] = []
    gap = int(round(min_gap_s / win))
    for idx in order:
        if sm[idx] < thr:
            break
        if all(abs(idx - c) >= gap for c in chosen):
            chosen.append(idx)
        if len(chosen) >= max_clips:
            break

    moments = []
    for idx in sorted(chosen):
        peak = idx * win
        start = max(0.0, peak - pre)
        end = min(duration, peak + post)
        if end - start < 6.0:
            continue
        moments.append({"peak_sec": round(peak, 1), "start": round(start, 1),
                        "end": round(end, 1), "score": float(sm[idx])})
    # normalise score to 0..100 for display
    if moments:
        mx = max(m["score"] for m in moments)
        for m in moments:
            m["score"] = round(100 * m["score"] / mx)
    return moments


# ---------------------------------------------------------------------------
# render — blurred full-pitch 9:16 + optional top banner
# ---------------------------------------------------------------------------

def _banner_ass(text: str, width: int, height: int) -> str:
    text = text.replace("{", "(").replace("}", ")")
    return f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Top,DejaVu Sans,82,&H0031E1FF,&H0031E1FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,6,3,8,80,80,180,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,9:59:59.00,Top,,0,0,0,,{text}
"""


def _audio_graph(has_orig: bool, music: str | None, mode: str, gain: float,
                normalize: bool) -> tuple[list[str], str]:
    """Build (extra_inputs, audio_filter_chain_ending_in_[aout])."""
    extra: list[str] = []
    # original audio, optionally loudness-normalised
    base = "[0:a]loudnorm=I=-14:TP=-1.5:LRA=11[o]" if normalize else "[0:a]anull[o]"
    if not music:
        return extra, base + ";[o]anull[aout]"
    extra = ["-stream_loop", "-1", "-i", music]   # loop music to cover the clip
    m = f"[1:a]volume={gain}[m]"
    if mode == "replace":
        # music only (ignore commentary); trim handled by -t on output
        return extra, f"{m};[m]anull[aout]"
    if mode == "bed":
        # simple underlay: commentary full, music low, mixed
        return extra, f"{base};{m};[o][m]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[aout]"
    # default 'duck': music ducks under commentary via sidechain
    return extra, (
        f"{base};{m};"
        f"[m][o]sidechaincompress=threshold=0.02:ratio=12:attack=5:release=350[mc];"
        f"[mc][o]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[aout]"
    )


def render_clip(src_video: Path, start: float, end: float, out_path: Path,
                *, title: str = "", width: int = 1080, height: int = 1920,
                normalize: bool = True, music: str | None = None,
                music_mode: str = "duck", music_gain: float = 0.35) -> Path:
    out_path = Path(out_path)
    work = out_path.parent
    work.mkdir(parents=True, exist_ok=True)

    vf = (
        f"[0:v]split[a][b];"
        f"[a]scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},boxblur=20:2[bg];"
        f"[b]scale={width}:-2[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2[vmix]"
    )
    vlast = "[vmix]"
    ass_path = None
    if title.strip():
        ass_path = work / f"{out_path.stem}.ass"
        ass_path.write_text(_banner_ass(title.strip(), width, height), encoding="utf-8")
        vf += f";[vmix]ass={ass_path.name}[vout]"
        vlast = "[vout]"

    extra_in, agraph = _audio_graph(True, music, music_mode, music_gain, normalize)
    filt = vf + ";" + agraph

    cmd = [FF, "-y", "-ss", f"{start}", "-t", f"{end - start}", "-i", str(src_video)]
    cmd += extra_in
    cmd += [
        "-filter_complex", filt,
        "-map", vlast, "-map", "[aout]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
        out_path.name,
    ]
    proc = subprocess.run(cmd, cwd=str(work), capture_output=True, text=True)
    if proc.returncode != 0 or not out_path.exists():
        raise RuntimeError(f"blur-pad render failed ({proc.returncode}): {(proc.stderr or '')[-900:]}")
    return out_path


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("stage", choices=["detect", "render", "finish"])
    p.add_argument("--max-clips", type=int, default=4)
    p.add_argument("--i", type=int, default=0)
    p.add_argument("--title", default="")
    p.add_argument("--music", default=None, help="path to a music track to mix in")
    p.add_argument("--music-mode", default="duck", choices=["duck","bed","replace"])
    p.add_argument("--music-gain", type=float, default=0.35)
    p.add_argument("--no-normalize", action="store_true")
    a = p.parse_args()
    st = _load()
    media = st["media"]

    if a.stage == "detect":
        moments = detect_moments(Path(media.audio_path), float(media.duration_sec),
                                 max_clips=a.max_clips)
        st["hl_moments"] = moments
        _save(st)
        for i, m in enumerate(moments):
            mm, ss = divmod(int(m["peak_sec"]), 60)
            print(f"{i}: peak {mm:02d}:{ss:02d} score {m['score']:>3}  cut {m['start']}-{m['end']}s")
        if not moments:
            print("no hype moments detected")

    elif a.stage == "render":
        m = st["hl_moments"][a.i]
        out = RUN / f"goal_{a.i:02d}.mp4"
        render_clip(Path(media.video_path), m["start"], m["end"], out, title=a.title,
                    normalize=not a.no_normalize, music=a.music,
                    music_mode=a.music_mode, music_gain=a.music_gain)
        st.setdefault("hl_rendered", {})[str(a.i)] = {
            "rank": a.i, "file": out.name, "title": a.title or media.title,
            "peak_sec": m["peak_sec"], "start": m["start"], "end": m["end"],
            "duration_sec": round(m["end"] - m["start"], 1), "score": m["score"],
            "source_url": st.get("url", ""), "source_title": media.title,
            "attribution": f'Clip from "{media.title}" — {st.get("url","")}',
        }
        _save(st)
        print(f"rendered goal {a.i} -> {out.name} ({m['end']-m['start']:.0f}s)")

    elif a.stage == "finish":
        clips = [st["hl_rendered"][k] for k in sorted(st.get("hl_rendered", {}), key=int)]
        (RUN / "manifest.json").write_text(json.dumps(
            {"source_url": st.get("url", ""), "source_title": media.title,
             "type": "highlights", "clips": clips}, indent=2), "utf-8")
        print(f"manifest written with {len(clips)} clips")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
