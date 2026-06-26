"""
src — core, framework-free pipeline stages for Shorts Autopilot.

`src/clips/*` holds the pure stage functions (fetch → transcribe → select →
reframe → captions → upload) that the higher-level `clips_auto/` orchestrators
call. Everything here is importable without a database, queue, or web UI; the
only side effects are reading/writing files and calling the OpenAI / YouTube
APIs you configure in `.env`.
"""
