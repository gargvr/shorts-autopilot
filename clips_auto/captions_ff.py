"""
Kinetic captions via ffmpeg + libass — a Remotion-free replacement for
src/clips/captions.add_captions.

Why: the committed remotion/node_modules holds the user's native (Windows)
esbuild/Chromium binaries, so `npx tsx render-clip.ts` can't run in a Linux
sandbox. libass is compiled into both the system ffmpeg and the bundled
imageio-ffmpeg, so we burn CapCut-style word-by-word captions with an ASS
karaoke track instead — same idea (rolling ~4-word chunks, the spoken word
highlighted), no browser render.

Drop-in: same (clip_video, words, out_path) contract as add_captions; `words`
are clip-local seconds. Original audio is preserved (-c:a copy).
"""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path

import imageio_ffmpeg

from src.clips.types import Word

log = logging.getLogger(__name__)

CHUNK_WORDS = 3
# CapCut-ish look: white text, the active word flips to a bright accent, heavy
# black outline so it reads over any footage. Colours are ASS &HAABBGGRR.
PRIMARY = "&H00FFFFFF"      # spoken/active fill is set per-word via \1c below
ACCENT = "&H0031E1FF"       # bright amber (BGR) for the currently-spoken word
OUTLINE = "&H00000000"
FONT = "DejaVu Sans"
FONT_SIZE = 78
MARGIN_V = 560              # lifted above broadcaster chyrons / lower-thirds


def _ts(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    return f"{h:d}:{m:02d}:{s:05.2f}"


def _esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "(").replace("}", ")")


def _chunks(words: list[Word], n: int) -> list[list[Word]]:
    out: list[list[Word]] = []
    cur: list[Word] = []
    for w in words:
        if not w.text.strip():
            continue
        cur.append(w)
        # Break on chunk size or on sentence-final punctuation.
        if len(cur) >= n or w.text.strip()[-1:] in ".!?":
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def _build_ass(words: list[Word], width: int, height: int, *, font: str = FONT, font_size: int = FONT_SIZE, margin_v: int = MARGIN_V) -> str:
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{font},{font_size},{PRIMARY},{PRIMARY},{OUTLINE},&H64000000,-1,0,0,0,100,100,0,0,1,6,3,2,120,120,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    for chunk in _chunks(words, CHUNK_WORDS):
        start = chunk[0].start
        end = chunk[-1].end
        parts = []
        for i, w in enumerate(chunk):
            if i > 0:
                gap_cs = round((w.start - chunk[i - 1].end) * 100)
                # consume any silence between words so karaoke stays in sync
                parts.append((f"{{\\kf{gap_cs}}} " if gap_cs > 0 else " "))
            dur_cs = max(1, round((w.end - w.start) * 100))
            # \kf sweeps the fill; flip the active word to the accent colour and
            # bump its scale a touch for the "pop".
            parts.append(
                f"{{\\kf{dur_cs}\\1c{ACCENT}\\fscx112\\fscy112}}{_esc(w.text.strip())}"
                f"{{\\1c{PRIMARY}\\fscx100\\fscy100}}"
            )
        text = "".join(parts)
        lines.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},Cap,,0,0,0,,{text}")
    return head + "\n".join(lines) + "\n"


def add_captions_ff(
    clip_video: Path,
    words: list[Word],
    out_path: Path,
    *,
    width: int = 1080,
    height: int = 1920,
    cfg: dict | None = None,
) -> Path:
    """Burn kinetic karaoke captions onto a 9:16 clip. Returns out_path."""
    clip_video = Path(clip_video)
    out_path = Path(out_path)
    work = out_path.parent
    work.mkdir(parents=True, exist_ok=True)
    ass_path = work / f"{out_path.stem}.ass"
    cap = (cfg or {}).get("captions", {})
    ass_path.write_text(
        _build_ass(
            words, width, height,
            font=cap.get("font", FONT),
            font_size=cap.get("font_size", FONT_SIZE),
            margin_v=cap.get("margin_v", MARGIN_V),
        ),
        encoding="utf-8",
    )

    ff = imageio_ffmpeg.get_ffmpeg_exe()
    # Run with cwd = work so we can reference the .ass by basename and dodge
    # ffmpeg filter path-escaping (colons/backslashes) entirely.
    cmd = [
        ff, "-y", "-i", clip_video.name if clip_video.parent == work else str(clip_video),
        "-vf", f"ass={ass_path.name}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "copy",
        out_path.name,
    ]
    # clip_video may live elsewhere; if so pass an absolute input path instead.
    if clip_video.parent != work:
        cmd[3] = str(clip_video)
    proc = subprocess.run(cmd, cwd=str(work), capture_output=True, text=True)
    if proc.returncode != 0 or not out_path.exists():
        raise RuntimeError(f"ffmpeg caption burn failed ({proc.returncode}): {(proc.stderr or '')[-800:]}")
    log.info("Captioned %s -> %s (%d words)", clip_video.name, out_path.name, len(words))
    return out_path
