"""
Shared ffmpeg helpers for the clip pipeline.

Every stage that touches media (fetch, transcribe chunking, reframe, captions)
needs ffmpeg. We use the binary bundled by imageio-ffmpeg — auto-downloaded on
first use — so the runner needs no system ffmpeg install (same approach as the
Cast v2 render path).

imageio_ffmpeg is imported lazily so this module import-checks without it.
"""

from __future__ import annotations

import logging
import subprocess

log = logging.getLogger(__name__)


def ffmpeg_exe() -> str:
    """Path to the bundled ffmpeg binary (auto-downloaded on first use)."""
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def run_ffmpeg(args: list[str], *, what: str = "ffmpeg") -> None:
    """Run `ffmpeg -y <args>`, raising with stderr tail on a non-zero exit.

    `-y` (overwrite) is always prepended; pass everything after it in `args`.
    """
    cmd = [ffmpeg_exe(), "-y", *args]
    log.debug("%s: %s", what, " ".join(cmd))
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        tail = proc.stderr[-800:] if proc.stderr else "no stderr"
        raise RuntimeError(f"{what} failed ({proc.returncode}): {tail}")
