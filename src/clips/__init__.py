"""
Clip-extractor pipeline (AllUGC "Clips from YouTube" feature).

Orchestrated by scripts/extract_clips.py on a GitHub Actions runner, this
package turns a long-form YouTube video into a handful of postable, captioned
9:16 clips that keep the *original speaker's* audio (no re-voicing):

    fetch      → download the source video + audio                  (fetch.py)
    transcribe → word-level timestamps via Whisper                  (transcribe.py)
    select     → a model picks the strongest self-contained moments (select.py)
    reframe    → active-speaker 9:16 crop, original audio kept       (reframe.py)
    captions   → kinetic word-by-word captions via Remotion         (captions.py)
    upload     → push finished reels to Supabase Storage            (upload.py)

Each stage hands off the typed structures in types.py. The package is additive
and isolated from the Cast v2 trees: its heavy deps live in
requirements-clips.txt, and the heavy third-party imports inside each module are
done lazily so this package imports cleanly even without them installed (lets
CI syntax-check the modules without the full ML stack).
"""
