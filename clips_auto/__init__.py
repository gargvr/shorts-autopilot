"""
clips_auto — standalone, additive wrapper around the clip-extractor pipeline.

Lets you go from a *topic* to finished, postable 9:16 captioned Shorts WITHOUT
the UI, Supabase, or GitHub Actions:

    discover.py  → find strong long-form source videos via the YouTube Data API
    run_local.py → fetch → transcribe → select → reframe → caption → write files
    captions_ff.py → ffmpeg/libass kinetic captions (Remotion-free; the committed
                     remotion/node_modules holds the user's native binaries and
                     can't run in a Linux sandbox)

Nothing here imports from or mutates the existing trees beyond *calling* the
pure stage functions in src/clips/* (fetch_source / transcribe / select_moments
/ cut_segment / reframe_to_vertical / grab_poster). All output lands under
clips_auto/runs/<timestamp>/.
"""
