"""
utils — tiny, dependency-free helpers shared across the pipeline.

PROJECT_ROOT is the one thing every stage needs: an absolute anchor for the
scratch/output directories (so a job's intermediate files always land in a
predictable place regardless of the current working directory).

This module is intentionally stdlib-only. Heavier helpers belong in the stage
that needs them, not here.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

# Repository root = the parent of this `src/` package. Override with
# SHORTS_PROJECT_ROOT if you want scratch/output to live somewhere else
# (e.g. a fast scratch disk in CI).
PROJECT_ROOT: Path = Path(
    os.environ.get("SHORTS_PROJECT_ROOT", Path(__file__).resolve().parent.parent)
).resolve()


def slugify(text: str, max_len: int = 60) -> str:
    """Lowercase, hyphenated, filesystem-safe slug from arbitrary text."""
    s = re.sub(r"[^A-Za-z0-9]+", "-", text or "").strip("-").lower()
    return s[:max_len] or "clip"
