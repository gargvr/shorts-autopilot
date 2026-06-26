"""
Kinetic captions via ffmpeg + libass — CapCut-style word-by-word karaoke.

This is the production caption renderer for quick-reels: it replaces the
Remotion `src/clips/captions.add_captions` path. Ported from the standalone
`clips_auto/captions_ff.py` (which the operator preferred — the karaoke
animation, the white->amber active-word colour flip, and the bold outlined font
that stays legible over any footage) and made RESOLUTION-ADAPTIVE so the font
size and margins scale to whatever size the reel actually is, rather than
assuming 1080x1920.

libass is compiled into both system ffmpeg and the bundled imageio-ffmpeg, so
this needs no browser/Remotion render. Drop-in: same (clip_video, words,
out_path) contract as add_captions; `words` are clip-local seconds. Original
audio is preserved (-c:a copy).
"""
from __future__ import annotations

import logging
import re
import subprocess
from pathlib import Path

import imageio_ffmpeg

from src.clips.types import Word

log = logging.getLogger(__name__)

CHUNK_WORDS = 3
# CapCut-ish look: white text, the active word flips to a bright accent, heavy
# black outline so it reads over any footage. Colours are ASS &HAABBGGRR.
PRIMARY = "&H00FFFFFF"      # white fill
ACCENT = "&H0031E1FF"       # bright amber (BGR) for the currently-spoken word
OUTLINE = "&H00000000"      # black outline
FONT = "DejaVu Sans"
# Sizes below were tuned at 1080x1920; _build_ass scales them to the real reel
# height so captions look identical at 720x1280, 1024x1820, etc.
_REF_H = 1920
_FONT_SIZE = 78
_MARGIN_V = 430            # lower third (~77% from top): platform-safe, clears IG/TT UI
_OUTLINE_PX = 6
_SHADOW_PX = 3


def _probe_dims(video: Path) -> tuple[int, int]:
    """Read the video's WxH from ffmpeg -i stderr. Falls back to 1080x1920."""
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    proc = subprocess.run(
        [ff, "-hide_banner", "-i", str(video)],
        capture_output=True, text=True, encoding="utf-8", errors="ignore",
    )
    # e.g. "Stream #0:0 ... yuv420p, 1080x1920, ..." — take the first WxH.
    m = re.search(r",\s*(\d{2,5})x(\d{2,5})", proc.stderr)
    if m:
        return int(m.group(1)), int(m.group(2))
    return 1080, 1920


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


def _build_ass(words: list[Word], width: int, height: int) -> str:
    scale = height / _REF_H
    font_size = max(12, round(_FONT_SIZE * scale))
    margin_v = max(0, round(_MARGIN_V * scale))
    outline = max(1, round(_OUTLINE_PX * scale))
    shadow = max(0, round(_SHADOW_PX * scale))
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{FONT},{font_size},{PRIMARY},{PRIMARY},{OUTLINE},&H64000000,-1,0,0,0,100,100,0,0,1,{outline},{shadow},2,120,120,{margin_v},1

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
    width: int | None = None,
    height: int | None = None,
) -> Path:
    """Burn kinetic karaoke captions onto a 9:16 clip. Returns out_path.

    width/height default to the input video's real dimensions (probed) so the
    font + margins scale correctly to whatever size the reel is."""
    clip_video = Path(clip_video).resolve()
    out_path = Path(out_path)
    if width is None or height is None:
        width, height = _probe_dims(clip_video)
    work = out_path.parent
    work.mkdir(parents=True, exist_ok=True)
    work = work.resolve()
    ass_path = work / f"{out_path.stem}.ass"
    ass_path.write_text(_build_ass(words, width, height), encoding="utf-8")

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
    if clip_video.parent != work:
        cmd[3] = str(clip_video)
    proc = subprocess.run(cmd, cwd=str(work), capture_output=True, text=True)
    if proc.returncode != 0 or not out_path.exists():
        raise RuntimeError(
            f"ffmpeg caption burn failed ({proc.returncode}): {(proc.stderr or '')[-800:]}"
        )
    log.info("Captioned %s -> %s (%dx%d, %d words)",
             clip_video.name, out_path.name, width, height, len(words))
    return out_path
