"""
Stage 3 — select the strongest moments.

Feeds the timestamped transcript to gpt-4o (via instructor — same idiom as
src/idea_generator.py) and gets back the best handful of self-contained
segments to clip. The model returns *line-index ranges* into a pre-segmented,
timestamped transcript rather than raw seconds, so the in/out points always
land on real word boundaries instead of hallucinated timecodes; we map those
indices back to exact seconds here.

Scores are attention signals only — Hook / Hold / Shareability — never
click/conversion attribution, which isn't trackable on IG/TikTok/YT Shorts
(the D2C attribution constraint). Cost is logged best-effort; a missing persona
never breaks the run.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from typing import Literal

import instructor
from openai import OpenAI
from pydantic import BaseModel, Field, field_validator

from src.clips.types import Moment, Signal, Transcript, Word

log = logging.getLogger(__name__)

MODEL = "gpt-4o"
TEMPERATURE = 0.4
MAX_RETRIES = 2
_WORDS_PER_LINE = 12
_MIN_CLIP_SEC = 5.0

# Target-length bands (seconds), mirroring TARGET_LENGTHS in
# content-engine-ui/lib/clips.ts. Keep the two in sync.
_BANDS: dict[str, tuple[float, float]] = {
    "auto": (18.0, 75.0),
    "short": (15.0, 30.0),
    "medium": (30.0, 60.0),
    "long": (60.0, 90.0),
}

_PLATFORMS = ("youtube", "instagram", "tiktok")
Platform = Literal["youtube", "instagram", "tiktok"]


# -----------------------------------------------------------------------------
# Pre-segmented, timestamped transcript lines (the index space the model picks
# ranges in).
# -----------------------------------------------------------------------------

@dataclass
class _Line:
    idx: int
    start: float
    end: float
    text: str


def _build_lines(words: list[Word], max_words: int = _WORDS_PER_LINE) -> list[_Line]:
    """Group words into short, timestamped lines, breaking on sentence ends or
    every `max_words` — whichever comes first."""
    lines: list[_Line] = []
    cur: list[Word] = []
    for w in words:
        cur.append(w)
        ends_sentence = w.text.strip().endswith((".", "!", "?", "…"))
        if len(cur) >= max_words or ends_sentence:
            lines.append(_make_line(len(lines), cur))
            cur = []
    if cur:
        lines.append(_make_line(len(lines), cur))
    return lines


def _make_line(idx: int, words: list[Word]) -> _Line:
    text = " ".join(w.text.strip() for w in words if w.text.strip())
    return _Line(idx=idx, start=words[0].start, end=words[-1].end, text=text)


def _mmss(sec: float) -> str:
    s = max(0, int(sec))
    return f"{s // 60}:{s % 60:02d}"


# -----------------------------------------------------------------------------
# Output schema — instructor enforces this; validation failures trigger a retry.
# -----------------------------------------------------------------------------

class _SelectedMoment(BaseModel):
    start_line: int = Field(description="Index of the first transcript line of the clip.")
    end_line: int = Field(description="Index of the last transcript line (inclusive).")
    title: str = Field(description="A scroll-stopping hook headline for the clip (≤70 chars).")
    rationale: str = Field(description="One sentence: why this moment will travel.")
    caption: str = Field(description="A ready-to-edit social caption (≤180 chars, 2-4 hashtags).")
    platforms: list[Platform] = Field(description="Which short-form surfaces this clip suits best.")
    hook: int = Field(description="0-100: strength of the first ~3 seconds.")
    hold: int = Field(description="0-100: how well it holds attention to the end.")
    shareability: int = Field(description="0-100: how likely a viewer is to share it.")

    @field_validator("hook", "hold", "shareability")
    @classmethod
    def _clamp_0_100(cls, v: int) -> int:
        return max(0, min(100, int(v)))

    @field_validator("end_line")
    @classmethod
    def _end_after_start(cls, v: int, info) -> int:
        start = info.data.get("start_line")
        if start is not None and v < start:
            raise ValueError(f"end_line ({v}) must be >= start_line ({start})")
        return v


class _Selection(BaseModel):
    moments: list[_SelectedMoment]


# -----------------------------------------------------------------------------
# Prompt assembly
# -----------------------------------------------------------------------------

_SYSTEM = (
    "You are a world-class short-form video editor. From a long-form talking-head "
    "or podcast transcript, you select the moments most likely to perform as "
    "standalone vertical clips (Reels / Shorts / TikTok).\n\n"
    "A great clip:\n"
    "- Is SELF-CONTAINED: it makes complete sense to someone who never saw the source.\n"
    "- Opens on a strong hook in the first seconds (a bold claim, a question, a stat, tension).\n"
    "- Contains one complete thought or story beat — never cut off mid-sentence.\n"
    "- Is emotionally charged, surprising, contrarian, useful, or quotable.\n\n"
    "Judge clips ONLY on attention/engagement (Hook, Hold, Shareability). Never "
    "reference clicks, conversions, sales, or link tracking — those aren't "
    "measurable on these surfaces."
)


def _build_user_message(lines: list[_Line], band: tuple[float, float], max_clips: int) -> str:
    lo, hi = band
    body = "\n".join(f"{ln.idx} [{_mmss(ln.start)}] {ln.text}" for ln in lines)
    return (
        f"Select up to {max_clips} of the strongest, non-overlapping clips from the "
        f"transcript below (fewer if the source doesn't support that many).\n\n"
        f"TARGET LENGTH: each clip should run roughly {lo:.0f}-{hi:.0f} seconds. Choose a "
        f"line range whose timestamps span about that long.\n\n"
        f"For each clip return: start_line, end_line (inclusive indices into the lines "
        f"below), a hook title, a one-sentence rationale, a social caption, the best "
        f"platforms, and Hook/Hold/Shareability scores (0-100).\n\n"
        f"TRANSCRIPT LINES (index [mm:ss] text):\n{body}\n"
    )


# -----------------------------------------------------------------------------
# Main entry point
# -----------------------------------------------------------------------------

def select_moments(
    transcript: Transcript,
    target_length: str,
    *,
    conn=None,
    persona_id: str | None = None,
    max_clips: int = 5,
) -> list[Moment]:
    """Pick the top moments. Returns ranked Moments (best first); [] if none."""
    lines = _build_lines(transcript.words)
    if not lines:
        log.warning("No transcript lines to select from.")
        return []
    if len(lines) > 6000:
        log.warning(
            "Transcript is very long (%d lines) — may approach the model's context limit.",
            len(lines),
        )

    band = _BANDS.get(target_length, _BANDS["auto"])
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is not set.")

    client = instructor.from_openai(OpenAI(api_key=api_key))
    user_msg = _build_user_message(lines, band, max_clips)

    log.info("Selecting up to %d moments from %d lines (band=%s)", max_clips, len(lines), target_length)
    start = time.monotonic()
    result, completion = client.chat.completions.create_with_completion(
        model=MODEL,
        response_model=_Selection,
        messages=[
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": user_msg},
        ],
        max_retries=MAX_RETRIES,
        temperature=TEMPERATURE,
    )
    duration_ms = int((time.monotonic() - start) * 1000)

    moments = _to_moments(result.moments, lines, band)
    _log_cost(conn, persona_id, completion, duration_ms)
    log.info("Selected %d moment(s) in %dms", len(moments), duration_ms)
    return moments[:max_clips]


def _to_moments(
    selected: list[_SelectedMoment],
    lines: list[_Line],
    band: tuple[float, float],
) -> list[Moment]:
    """Map model line-ranges to exact-second Moments; clamp to band, drop
    too-short or overlapping picks, and rank by score."""
    lo, hi = band
    n = len(lines)
    built: list[Moment] = []

    for m in selected:
        s = max(0, min(n - 1, m.start_line))
        e = max(s, min(n - 1, m.end_line))
        start_sec = lines[s].start
        end_sec = lines[e].end
        if end_sec - start_sec > hi:
            end_sec = start_sec + hi
        if end_sec - start_sec < _MIN_CLIP_SEC:
            continue

        platforms = [p for p in m.platforms if p in _PLATFORMS] or list(_PLATFORMS)
        score = round(0.4 * m.hook + 0.3 * m.hold + 0.3 * m.shareability)
        excerpt = " ".join(ln.text for ln in lines[s : e + 1]).strip()
        if len(excerpt) > 200:
            excerpt = excerpt[:197].rstrip() + "…"

        built.append(
            Moment(
                start_sec=round(start_sec, 2),
                end_sec=round(end_sec, 2),
                title=m.title.strip(),
                rationale=m.rationale.strip(),
                caption=m.caption.strip(),
                transcript_line=excerpt,
                platforms=platforms,
                signals=[
                    Signal("Hook", m.hook),
                    Signal("Hold", m.hold),
                    Signal("Shareability", m.shareability),
                ],
                score=score,
            )
        )

    built.sort(key=lambda mo: mo.score, reverse=True)
    return _drop_overlaps(built)


def _drop_overlaps(moments: list[Moment]) -> list[Moment]:
    """Greedily keep higher-scored clips, dropping any whose midpoint falls
    inside an already-accepted clip's span."""
    kept: list[Moment] = []
    for mo in moments:
        mid = (mo.start_sec + mo.end_sec) / 2
        if any(k.start_sec <= mid <= k.end_sec for k in kept):
            continue
        kept.append(mo)
    return kept


def _log_cost(conn, persona_id: str | None, completion, duration_ms: int) -> None:
    """Best-effort api_calls row for the selection spend. Never fatal."""
    if conn is None or not persona_id:
        return
    try:
        from src.cost import llm_cost, log_api_call
        from src.db import transaction

        usage = completion.usage
        cost = llm_cost(MODEL, usage.prompt_tokens, usage.completion_tokens)
        with transaction(conn):
            log_api_call(
                conn,
                persona_id=persona_id,
                post_id=None,
                service="openai",
                endpoint="chat/completions",
                model=MODEL,
                request_payload="clip moment selection",
                response_status=200,
                tokens_input=usage.prompt_tokens,
                tokens_output=usage.completion_tokens,
                cost_usd=cost.cost_usd,
                duration_ms=duration_ms,
            )
    except Exception as exc:  # noqa: BLE001 — cost logging must never break a job
        log.warning("Selection cost logging skipped: %s", exc)
