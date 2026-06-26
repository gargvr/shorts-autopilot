"""
Stage 2 — transcribe with word-level timestamps.

Runs the source audio through OpenAI Whisper (model "whisper-1", chosen
specifically because verbose_json + timestamp_granularities=["word"] returns
reliable per-word timings — the raw material the kinetic captions need).

Long sources are split into <25 MB pieces (the API's hard cap) and stitched
back with each chunk's time offset, so word timings stay absolute to the
source video.

Cost is logged best-effort to api_calls (Whisper bills per minute, so it's
computed from duration, not tokens). Logging is skipped when no persona is
attached — jobs run fine without one — and never breaks a run.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from src.clips.ffmpeg import run_ffmpeg
from src.clips.types import SourceMedia, Transcript, Word

log = logging.getLogger(__name__)

_WHISPER_MODEL = "whisper-1"
_WHISPER_USD_PER_MIN = 0.006  # OpenAI whisper-1 list price
# 20 min mono @ 64 kbps ≈ 9.6 MB — safely under the API's 25 MB cap.
_CHUNK_SEC = 1200


def transcribe(
    media: SourceMedia,
    *,
    conn=None,
    persona_id: str | None = None,
) -> Transcript:
    """Transcribe the source audio to a flat, time-ordered word list."""
    from openai import OpenAI

    client = OpenAI(api_key=os.environ["OPENAI_API_KEY"])
    chunks = _split_audio(media.audio_path, media.duration_sec)

    words: list[Word] = []
    texts: list[str] = []
    language: str | None = None

    for chunk_path, offset in chunks:
        log.info("Transcribing %s (offset %.0fs)", chunk_path.name, offset)
        with chunk_path.open("rb") as fh:
            resp = client.audio.transcriptions.create(
                model=_WHISPER_MODEL,
                file=fh,
                response_format="verbose_json",
                timestamp_granularities=["word"],
            )
        language = language or _attr(resp, "language")
        text = (_attr(resp, "text") or "").strip()
        if text:
            texts.append(text)
        for w in _attr(resp, "words") or []:
            token = _attr(w, "word")
            start = _attr(w, "start")
            end = _attr(w, "end")
            if token is None or start is None or end is None:
                continue
            words.append(
                Word(text=str(token), start=float(start) + offset, end=float(end) + offset)
            )

    words.sort(key=lambda w: w.start)
    transcript = Transcript(text=" ".join(texts), words=words, language=language)
    log.info("Transcribed %d words (%s)", len(words), language or "lang?")

    _log_cost(conn, persona_id, media.duration_sec)
    return transcript


def _split_audio(audio_path: Path, duration_sec: float) -> list[tuple[Path, float]]:
    """Cut the audio into <=_CHUNK_SEC pieces, returning (path, offset_sec).

    Short sources transcribe in one shot. Each chunk is re-encoded from an
    exact -ss start, so its offset is precise (no boundary drift)."""
    if duration_sec <= _CHUNK_SEC + 1:
        return [(audio_path, 0.0)]

    work = audio_path.parent
    out: list[tuple[Path, float]] = []
    start = 0.0
    idx = 0
    while start < duration_sec:
        chunk = work / f"audio_chunk_{idx:03d}.mp3"
        run_ffmpeg(
            [
                "-ss", f"{start:.3f}",
                "-t", str(_CHUNK_SEC),
                "-i", str(audio_path),
                "-ac", "1", "-ar", "16000", "-b:a", "64k",
                str(chunk),
            ],
            what=f"audio chunk {idx}",
        )
        if not chunk.exists() or chunk.stat().st_size == 0:
            break
        out.append((chunk, start))
        start += _CHUNK_SEC
        idx += 1
    return out or [(audio_path, 0.0)]


def _attr(obj, name: str):
    """Read a field from an SDK object or a plain dict (the Whisper SDK returns
    typed objects; stay lenient in case of dict-shaped responses)."""
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def _log_cost(conn, persona_id: str | None, duration_sec: float) -> None:
    """Best-effort api_calls row for the transcription spend. Never fatal."""
    if conn is None or not persona_id:
        return
    try:
        from src.cost import log_api_call

        minutes = max(0.0, duration_sec) / 60.0
        cost = minutes * _WHISPER_USD_PER_MIN
        log_api_call(
            conn,
            persona_id=persona_id,
            post_id=None,
            service="openai",
            endpoint="audio.transcriptions",
            model=_WHISPER_MODEL,
            request_payload=f"{minutes:.1f} min",
            response_status=200,
            cost_usd=round(cost, 6),
        )
        conn.commit()
    except Exception as exc:  # noqa: BLE001 — cost logging must never break a job
        log.warning("Whisper cost logging skipped: %s", exc)
