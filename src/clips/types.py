"""
Shared dataclasses + workspace paths for the clip-extractor pipeline.

These are the typed hand-offs between the stages in src/clips/ (fetch →
transcribe → select → reframe → captions → upload). They mirror the
ExtractedClip / ClipJob shapes the UI renders (content-engine-ui/lib/clips.ts).

Deliberately stdlib-only so every stage *and* the orchestrator can import this
without pulling yt-dlp / torch / mediapipe.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from src.utils import PROJECT_ROOT

# Per-job scratch space. The workflow uploads output/ as an artifact, so a
# job's intermediate + final files land under output/clips/<job_id>/ and are
# retrievable for debugging a run.
OUTPUT_ROOT = PROJECT_ROOT / "output" / "clips"


def job_workdir(job_id: str) -> Path:
    """Scratch directory for one extraction job (callers create on demand)."""
    return OUTPUT_ROOT / job_id


@dataclass
class SourceMedia:
    """The downloaded long-form source: a merged video file + an extracted
    mono audio track for transcription, plus metadata from yt-dlp."""

    video_path: Path
    audio_path: Path
    video_id: str
    title: str
    duration_sec: float
    width: int
    height: int
    fps: float


@dataclass
class Word:
    """One transcript token with absolute source-video timing (seconds)."""

    text: str
    start: float
    end: float


@dataclass
class Transcript:
    """Full transcript text + the flat, time-ordered word list it came from."""

    text: str
    words: list[Word]
    language: str | None = None


@dataclass
class Signal:
    """A named 0..100 attention-score component (Hook / Hold / Shareability).

    Engagement only — never click/conversion attribution. Per-post link
    tracking is impossible on IG/TikTok/YT Shorts, so the product surfaces
    attention signals, not clicks (see the D2C attribution constraint)."""

    label: str
    value: int


@dataclass
class Moment:
    """A selected, self-contained segment of the source, chosen by the model.

    Times are absolute seconds into the source video; reframe/captions rebase
    them to clip-local time."""

    start_sec: float
    end_sec: float
    title: str
    rationale: str
    caption: str
    transcript_line: str
    platforms: list[str]
    signals: list[Signal]
    score: int

    @property
    def duration_sec(self) -> float:
        return max(0.0, self.end_sec - self.start_sec)


@dataclass
class RenderedClip:
    """A finished, postable clip: the captioned 9:16 reel on disk (+ a poster
    frame), the source moment it came from, and the words within it rebased to
    clip-local time (so the caption renderer needs no global offsets)."""

    rank: int
    clip_id: str
    moment: Moment
    video_path: Path
    poster_path: Path | None
    words: list[Word]


def slice_words(words: list[Word], start_sec: float, end_sec: float) -> list[Word]:
    """Words overlapping [start, end], rebased to clip-local time (seconds from
    the clip's start) and clamped to the clip duration. Used to hand the
    captions stage exactly the words inside one moment."""
    dur = max(0.0, end_sec - start_sec)
    out: list[Word] = []
    for w in words:
        if w.end <= start_sec or w.start >= end_sec:
            continue
        s = max(0.0, w.start - start_sec)
        e = min(dur, w.end - start_sec)
        if e <= s:
            continue
        out.append(Word(text=w.text, start=s, end=e))
    return out
