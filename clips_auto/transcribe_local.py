"""
Local, API-free transcription via faster-whisper (CPU).
Chunked + checkpointed. tmp wav under PIPBUILD_TMP.
"""
from __future__ import annotations

import argparse
import pickle
import subprocess
import sys
from pathlib import Path

import imageio_ffmpeg

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
from src.clips.types import Transcript, Word

import os as _os
RUN = Path(__file__).resolve().parent / "runs" / _os.environ.get("CLIPS_AUTO_RUN", "current")
STATE = RUN / "state.pkl"


def _load() -> dict:
    return pickle.loads(STATE.read_bytes())


def _save(st: dict) -> None:
    STATE.write_bytes(pickle.dumps(st))


def _cut(audio: Path, start: float, length: float) -> Path:
    _tmp = Path(_os.environ.get("PIPBUILD_TMP", "/tmp/pipbuild"))
    _tmp.mkdir(parents=True, exist_ok=True)
    out = _tmp / f"_tl_{int(start):04d}.wav"
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    subprocess.run([ff, "-y", "-ss", str(start), "-t", str(length), "-i", str(audio),
                    "-ar", "16000", "-ac", "1", str(out)],
                   capture_output=True, check=True)
    return out


def transcribe_chunk(start: float, length: float, model_size: str) -> list[Word]:
    from faster_whisper import WhisperModel
    st = _load()
    audio = Path(st["media"].audio_path)
    chunk = _cut(audio, start, length)
    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    _lang = _os.environ.get("CLIPS_LANG", "en")
    segs, _ = model.transcribe(str(chunk), word_timestamps=True, language=_lang, vad_filter=False)
    words = []
    for s in segs:
        for w in (s.words or []):
            tok = (w.word or "").strip()
            if tok:
                words.append(Word(text=tok, start=float(w.start) + start, end=float(w.end) + start))
    try:
        chunk.unlink(missing_ok=True)
    except OSError:
        pass
    st.setdefault("tl_words", []).extend([(w.text, w.start, w.end) for w in words])
    _save(st)
    return words


def finalize() -> int:
    st = _load()
    raw = sorted(st.get("tl_words", []), key=lambda t: t[1])
    words = [Word(text=t, start=s, end=e) for (t, s, e) in raw]
    text = " ".join(w.text for w in words)
    st["transcript"] = Transcript(text=text, words=words, language=_os.environ.get("CLIPS_LANG", "en"))
    _save(st)
    print("finalized transcript: %d words, %d chars" % (len(words), len(text)))
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--start", type=float, default=0.0)
    p.add_argument("--len", type=float, default=90.0, dest="length")
    p.add_argument("--model", default="tiny")
    p.add_argument("--finalize", action="store_true")
    a = p.parse_args()
    if a.finalize:
        return finalize()
    ws = transcribe_chunk(a.start, a.length, a.model)
    print("chunk start=%s len=%s: +%d words (total %d)" % (a.start, a.length, len(ws), len(_load().get("tl_words", []))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
