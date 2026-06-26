"""
Stage 6 (disabled in this template) — clip storage upload.

The original project pushed finished clips to object storage so a web UI could
read them. This open template has no backend, so that coupling is intentionally
removed: finished clips simply stay on disk under clips_auto/runs/<run>/ and are
published straight to YouTube by clips_auto/upload_run.py.

This stub is kept only so any older imports keep resolving. It performs no
network I/O.
"""
from __future__ import annotations

from pathlib import Path


def upload_clip(
    job_id: str,
    clip_id: str,
    video_path: Path,
    *,
    poster_path: "Path | None" = None,
) -> "tuple[str, str | None]":
    """No-op: returns the local file paths instead of uploading anywhere."""
    poster = str(poster_path) if poster_path else None
    return (str(video_path), poster)
