"""
Stage 1 — fetch the source video.

Two source flavours, picked by `source_type`:

  source_type='youtube' (default) — yt-dlp downloads a YouTube video
    (video+audio, capped at 1080p), merges to MP4, then extracts a mono
    16 kHz MP3 for transcription. Bundled ffmpeg via imageio-ffmpeg so no
    system ffmpeg is required on the runner.

  source_type='upload' — the user uploaded a video directly into R2 via the
    /clips UI's "Upload video" tab. We get a presigned GET URL here, do a
    plain HTTP stream-to-disk (no yt-dlp), probe metadata via `ffmpeg -i`,
    and extract audio the same way the YouTube path does. Skips ALL of the
    YouTube bot-gate stuff below — that's the whole point of this branch.

Heavy deps (yt_dlp, imageio_ffmpeg) are imported lazily inside the functions so
import-checking this module doesn't require them to be installed.

YouTube bot-gates cloud IPs ("Sign in to confirm you're not a bot"). The
production fix in this pipeline is to route egress through Cloudflare WARP
(set up in .github/workflows/clip_extract.yml — a docker container exposes
a SOCKS5 proxy on 1080, HTTP_PROXY/HTTPS_PROXY env vars point at it).
YouTube sees a Cloudflare IP, not a GH Actions IP. yt-dlp + pytubefix
auto-honour the proxy env vars — no code change required here for WARP.

Defence-in-depth chain (YouTube branch only):

1. WARP proxy (workflow-level) — primary. yt-dlp's requests transparently
   egress via Cloudflare. Set via HTTP_PROXY/HTTPS_PROXY.
2. yt-dlp `extractor_args.youtube.player_client = tv_embedded,mweb,android,web`
   — rotated player clients, distinct endpoints. Helps if WARP rate-limits
   or YouTube starts gating WARP IPs too. Override via YTDLP_PLAYER_CLIENTS.
3. AUTO-FALLBACK on bot-check phrasing: retry via `pytubefix` (different
   innertube path = different bot-signature). pytubefix also honours
   HTTP_PROXY env so it benefits from WARP too.
4. Cookies (YTDLP_COOKIES_FILE) — last-resort operator-action path.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
from pathlib import Path

from src.clips.ffmpeg import ffmpeg_exe, run_ffmpeg
from src.clips.types import SourceMedia, job_workdir

log = logging.getLogger(__name__)

_MAX_HEIGHT = 1080

# yt-dlp player_client chain. When cookies are present (YTDLP_COOKIES_FILE
# set) we lead with `web` because it exposes the richest set of format
# combinations and authenticated requests don't trigger the bot-gate that
# `web` is otherwise weak against. When cookies are absent we lead with
# `tv_embedded`/`mweb` because they use distinct endpoints with weaker bot
# detection on cloud IPs. Override with YTDLP_PLAYER_CLIENTS env.
_DEFAULT_PLAYER_CLIENTS_WITH_COOKIES = "web,tv_embedded,mweb,android"
_DEFAULT_PLAYER_CLIENTS_NO_COOKIES = "tv_embedded,mweb,android,web"


def _is_bot_check_error(exc: BaseException) -> bool:
    """Detect YouTube's bot-check phrasing across yt-dlp wrappers."""
    msg = str(exc).lower()
    return (
        "sign in to confirm" in msg
        or "confirm you" in msg and "bot" in msg
        or "use --cookies" in msg
    )


def fetch_source(
    source_url: str,
    job_id: str,
    *,
    video_id: str | None = None,
    source_type: str = "youtube",
) -> SourceMedia:
    """Download + prepare the source media for a job. Raises on failure.

    source_type='youtube' (default) → yt-dlp with bot-bypass fallbacks.
    source_type='upload'           → plain HTTP fetch from a presigned R2 URL.

    Both branches end at the same SourceMedia contract so downstream stages
    (transcribe, select, reframe, captions) don't care which path ran.
    """
    if source_type == "upload":
        return _fetch_from_url(source_url, job_id, video_id=video_id)
    if source_type == "youtube":
        return _fetch_from_youtube(source_url, job_id, video_id=video_id)
    raise ValueError(
        f"Unknown source_type {source_type!r}; expected 'youtube' or 'upload'."
    )


# -----------------------------------------------------------------------------
# Branch 1 — upload (R2 presigned GET URL → stream to disk → probe → audio).
# Used when the operator picks "Upload video" in /clips instead of pasting a
# YouTube link. The UI hands us a presigned GET URL that's valid for ~4 hours
# (long enough for a fetch + transcribe + render cycle).
# -----------------------------------------------------------------------------

def _fetch_from_url(
    source_url: str,
    job_id: str,
    *,
    video_id: str | None,
) -> SourceMedia:
    """Stream-download an already-uploaded video, probe it, extract audio."""
    import urllib.error
    import urllib.request

    work = job_workdir(job_id)
    work.mkdir(parents=True, exist_ok=True)
    video_path = work / "source.mp4"

    # SSRF guard: source_url comes from --source-url on manual dispatch, so
    # block file://, internal hosts, and metadata IPs before we fetch it. The
    # UI gate (isR2UploadUrl) only covers UI-triggered runs; this covers all.
    from src.net_guard import assert_public_url
    assert_public_url(source_url)

    # Don't log the full URL — presigned URLs contain signature material.
    log.info("Fetching uploaded source → %s", video_path)
    try:
        with urllib.request.urlopen(source_url, timeout=600) as resp:
            if resp.status != 200:
                raise RuntimeError(
                    f"Upload-source download failed: HTTP {resp.status}"
                )
            with open(video_path, "wb") as f:
                # 1 MB chunks — fast on local disk, gentle on memory.
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
    except urllib.error.HTTPError as e:
        raise RuntimeError(
            f"Upload-source download failed: HTTP {e.code} {e.reason}"
        ) from e

    if not video_path.exists() or video_path.stat().st_size == 0:
        raise RuntimeError("Upload-source download produced no file.")

    duration, width, height, fps = _probe_video(video_path)
    sz_mb = video_path.stat().st_size / 1024 / 1024
    log.info(
        "Fetched upload (%.1f MB) — %.0fs, %dx%d @ %.2ffps",
        sz_mb, duration, width, height, fps,
    )

    audio_path = work / "audio.mp3"
    _extract_audio(video_path, audio_path)

    return SourceMedia(
        video_path=video_path,
        audio_path=audio_path,
        # No YouTube id for uploads; fall back to the synthetic id the UI
        # passed (typically the job_id prefix). Used only for display +
        # cache keys, never for re-fetching, so anything stable is fine.
        video_id=video_id or f"upload_{job_id[:8]}",
        title="Uploaded video",  # no title metadata on a raw upload
        duration_sec=duration,
        width=width,
        height=height,
        fps=fps,
    )


def _probe_video(path: Path) -> tuple[float, int, int, float]:
    """Probe duration/dimensions/fps via `ffmpeg -i` stderr parsing.

    imageio-ffmpeg ships ffmpeg but not ffprobe, so we parse the info dump
    ffmpeg writes to stderr when given a file with no output target. Same
    trick scripts/_test_clips_local.py uses; lifted here so the upload
    branch doesn't depend on a test script.
    """
    proc = subprocess.run(
        [ffmpeg_exe(), "-hide_banner", "-i", str(path)],
        capture_output=True,
        text=True,
        errors="replace",
    )
    info = proc.stderr

    duration_sec = 0.0
    dm = re.search(r"Duration:\s+(\d+):(\d+):([\d.]+)", info)
    if dm:
        h, m, s = dm.groups()
        duration_sec = int(h) * 3600 + int(m) * 60 + float(s)

    width = height = 0
    fps = 0.0
    vm = re.search(
        r"Stream.*Video.*?(\d{2,5})x(\d{2,5}).*?(\d+(?:\.\d+)?)\s*fps",
        info,
        re.DOTALL,
    )
    if vm:
        width = int(vm.group(1))
        height = int(vm.group(2))
        fps = float(vm.group(3))

    return duration_sec, width, height, fps


# -----------------------------------------------------------------------------
# Branch 2 — youtube (yt-dlp + bot-bypass fallbacks). Unchanged behaviour.
# -----------------------------------------------------------------------------

def _fetch_from_youtube(
    source_url: str,
    job_id: str,
    *,
    video_id: str | None = None,
) -> SourceMedia:
    """Download a YouTube source via yt-dlp with pytubefix fallback on bot-check."""
    import yt_dlp

    work = job_workdir(job_id)
    work.mkdir(parents=True, exist_ok=True)
    ffmpeg = ffmpeg_exe()

    cookies_file = os.environ.get("YTDLP_COOKIES_FILE", "").strip()
    have_cookies = bool(cookies_file and Path(cookies_file).exists())
    default_clients = (
        _DEFAULT_PLAYER_CLIENTS_WITH_COOKIES if have_cookies
        else _DEFAULT_PLAYER_CLIENTS_NO_COOKIES
    )
    player_clients = (
        os.environ.get("YTDLP_PLAYER_CLIENTS", "").strip() or default_clients
    )
    extractor_args: dict[str, dict] = {
        "youtube": {"player_client": [c.strip() for c in player_clients.split(",") if c.strip()]},
    }

    # bgutil PO token provider — the workflow's "Set up bgutil PO token
    # provider" step exports BGUTIL_SERVER_HOME. yt-dlp's web client needs
    # PO tokens (cookies alone aren't enough on cloud IPs). Wired only when
    # the server dir exists.
    bgutil_server_home = os.environ.get("BGUTIL_SERVER_HOME", "").strip()
    if bgutil_server_home and Path(bgutil_server_home).exists():
        extractor_args["youtubepot-bgutilscript"] = {"server_home": bgutil_server_home}
        log.info("bgutil PO token provider wired: server_home=%s", bgutil_server_home)

    # Optional env override (e.g. "18/best[height<=360]") lets a caller pull a
    # lighter progressive stream when the network throttles big merged 1080p
    # downloads. Defaults to the original <=1080p selector chain.
    _fmt = os.environ.get("YTDLP_FORMAT", "").strip() or (
            # Preferred: <=1080p mp4 + m4a, merged. Most YouTube videos.
            f"bestvideo[height<={_MAX_HEIGHT}][ext=mp4]+bestaudio[ext=m4a]/"
            # Looser: any video <=1080p + any audio, merged.
            f"bestvideo[height<={_MAX_HEIGHT}]+bestaudio/"
            # Single combined stream at <=1080p (progressive download).
            f"best[height<={_MAX_HEIGHT}]/"
            # Drop the height cap if nothing under 1080p exists (some 4K-only
            # videos, livestream archives, etc.).
            f"bestvideo+bestaudio/"
            f"best/"
            # Truly last resort — any format yt-dlp can serve. Better than
            # failing the whole job; the reframe stage just downscales.
            f"worst"
    )
    ydl_opts: dict = {
        "format": _fmt,
        "merge_output_format": "mp4",
        "outtmpl": str(work / "source.%(ext)s"),
        "ffmpeg_location": ffmpeg,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "retries": 3,
        "fragment_retries": 3,
        "concurrent_fragment_downloads": 4,
        "cachedir": False,
        "extractor_args": extractor_args,
    }
    log.info("yt-dlp youtube.player_client chain: %s", player_clients)

    if have_cookies:
        ydl_opts["cookiefile"] = cookies_file
        log.info("Using yt-dlp cookies from %s", cookies_file)

    log.info("Fetching source %s → %s", source_url, work)
    info: dict | None = None
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(source_url, download=True)
    except Exception as ydl_err:
        if not _is_bot_check_error(ydl_err):
            raise
        log.warning(
            "yt-dlp hit bot-check on %s; falling back to pytubefix (different "
            "extraction path with its own client emulation).",
            source_url,
        )
        info = _fetch_via_pytubefix(source_url, work, ffmpeg)

    # extract_info can hand back a playlist-style dict even with noplaylist;
    # collapse to the first real entry.
    if info.get("_type") == "playlist" or "entries" in info:
        entries = [e for e in info.get("entries", []) if e]
        if not entries:
            raise RuntimeError(f"yt-dlp returned no downloadable entry for {source_url}")
        info = entries[0]

    video_path = _locate_download(work)
    if video_path is None:
        raise FileNotFoundError(f"Download produced no video file in {work}")

    audio_path = work / "audio.mp3"
    _extract_audio(video_path, audio_path)

    media = SourceMedia(
        video_path=video_path,
        audio_path=audio_path,
        video_id=str(info.get("id") or video_id or ""),
        title=str(info.get("title") or ""),
        duration_sec=float(info.get("duration") or 0.0),
        width=int(info.get("width") or 0),
        height=int(info.get("height") or 0),
        fps=float(info.get("fps") or 0.0),
    )
    log.info(
        "Fetched '%s' (%s) — %.0fs, %dx%d @ %.2ffps",
        media.title,
        media.video_id,
        media.duration_sec,
        media.width,
        media.height,
        media.fps,
    )
    return media


def _fetch_via_pytubefix(source_url: str, work: Path, ffmpeg: str) -> dict:
    """Fallback fetcher using pytubefix when yt-dlp hits YouTube bot-check.

    pytubefix is an actively-maintained fork of pytube that ships its own
    innertube client emulation. Its extraction path is structurally different
    from yt-dlp's — it speaks YouTube's mobile innertube API directly with
    rotated client fingerprints — so it succeeds on videos where yt-dlp's
    standard clients all 403.

    Downloads video-only + audio-only streams separately and muxes to mp4
    via ffmpeg (matches yt-dlp's output layout: source.mp4 in `work/`).
    Returns a yt-dlp-shaped info dict so the caller doesn't care which
    fetcher actually ran.
    """
    from pytubefix import YouTube

    yt = YouTube(source_url)
    # Adaptive streams (separate audio + video) so we can cap quality cleanly.
    video_stream = (
        yt.streams.filter(adaptive=True, only_video=True, file_extension="mp4")
        .order_by("resolution")
        .desc()
        .first()
    )
    audio_stream = (
        yt.streams.filter(adaptive=True, only_audio=True, file_extension="mp4")
        .order_by("abr")
        .desc()
        .first()
    )
    if video_stream is None or audio_stream is None:
        # Last-resort progressive (combined audio+video, usually 720p max).
        prog = (
            yt.streams.filter(progressive=True, file_extension="mp4")
            .order_by("resolution")
            .desc()
            .first()
        )
        if prog is None:
            raise RuntimeError(f"pytubefix returned no playable stream for {source_url}")
        prog.download(output_path=str(work), filename="source.mp4")
    else:
        v_tmp = work / "source_video.mp4"
        a_tmp = work / "source_audio.mp4"
        video_stream.download(output_path=str(work), filename=v_tmp.name)
        audio_stream.download(output_path=str(work), filename=a_tmp.name)
        out = work / "source.mp4"
        run_ffmpeg(
            [
                "-i", str(v_tmp),
                "-i", str(a_tmp),
                "-c:v", "copy",
                "-c:a", "aac",
                "-shortest",
                str(out),
            ],
            what="pytubefix mux",
        )
        for tmp in (v_tmp, a_tmp):
            try:
                tmp.unlink()
            except OSError:
                pass

    log.info("pytubefix fetched '%s' (%s)", yt.title, yt.video_id)

    # Build a yt-dlp-shaped info dict the caller already knows how to consume.
    return {
        "id": yt.video_id,
        "title": yt.title,
        "duration": float(yt.length or 0.0),
        "width": int(getattr(video_stream, "width", 0) or 0) if video_stream else 0,
        "height": int(getattr(video_stream, "resolution", "0p").rstrip("p") or 0)
        if video_stream
        else 0,
        "fps": float(getattr(video_stream, "fps", 0) or 0) if video_stream else 0.0,
    }


def _locate_download(work: Path) -> Path | None:
    """Find the merged output. merge_output_format=mp4 yields source.mp4, but
    fall back to the largest source.* (excluding the extracted audio) if the
    muxer chose another container."""
    mp4 = work / "source.mp4"
    if mp4.exists():
        return mp4
    candidates = sorted(
        (p for p in work.glob("source.*") if p.suffix.lower() != ".mp3"),
        key=lambda p: p.stat().st_size,
        reverse=True,
    )
    return candidates[0] if candidates else None


def _extract_audio(video_path: Path, audio_path: Path) -> None:
    """Downmix to mono 16 kHz MP3 — tiny, and exactly what Whisper wants."""
    run_ffmpeg(
        ["-i", str(video_path), "-vn", "-ac", "1", "-ar", "16000", "-b:a", "64k", str(audio_path)],
        what="audio extraction",
    )
    if not audio_path.exists():
        raise RuntimeError(f"ffmpeg produced no audio at {audio_path}")
