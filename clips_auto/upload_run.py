#!/usr/bin/env python3
"""
upload_run.py — upload ALL finished Shorts from one clips_auto run to YouTube.

Standalone uploader (no DB / persona / Supabase coupling): it reads a run's
goal_*.mp4 files + their caption files and posts each as a YouTube Short.

  python clips_auto/upload_run.py                       # newest run, DRY RUN
  python clips_auto/upload_run.py --run auto_..._porcgo  # a specific run
  python clips_auto/upload_run.py --run auto_..._porcgo --go               # actually upload (private)
  python clips_auto/upload_run.py --run auto_..._porcgo --go --privacy public
  python clips_auto/upload_run.py --run auto_..._porcgo --go --only 4       # just clip 04

SAFETY
  - Defaults to a DRY RUN (prints exactly what it would post). Add --go to upload.
  - Defaults to privacy=private. Use --privacy unlisted|public to change.
  - Writes an `uploaded.json` ledger in the run folder and SKIPS clips already
    uploaded, so re-running never double-posts. Use --force to re-upload.

ONE-TIME AUTH
  Needs YOUTUBE_CLIENT_ID + YOUTUBE_CLIENT_SECRET in .env (already present here).
  First --go run opens a browser for consent and saves a refresh token to
  clips_auto/.yt_token.json. Point at an existing channel token instead with
  --token-file <path> (e.g. credentials/youtube_token.json).

DEPS (already in requirements.txt): google-api-python-client,
  google-auth-oauthlib, google-auth, python-dotenv.

Caption source per clip (first that exists wins):
  1. posts/REFINED_clip_0N.txt   (hand-curated TITLE / CAPTION / HASHTAGS)
  2. manifest.json clip title    + POST_GUIDE hashtags
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(_ROOT / ".env")
RUNS = Path(__file__).resolve().parent / "runs"
DEFAULT_TOKEN = Path(__file__).resolve().parent / ".yt_token.json"

SCOPES = ["https://www.googleapis.com/auth/youtube.upload",
          "https://www.googleapis.com/auth/youtube.readonly"]
# YouTube video category. Default 24 = Entertainment (niche-agnostic). Override
# with YT_CATEGORY_ID in .env: 17 Sports · 20 Gaming · 10 Music · 25 News · 28 Tech.
CATEGORY_ID = os.environ.get("YT_CATEGORY_ID", "24")


# --------------------------------------------------------------------------- run discovery
def resolve_run(name: str | None) -> Path:
    if name:
        p = Path(name)
        if not p.is_absolute():
            p = RUNS / name
        if not p.is_dir():
            sys.exit(f"run not found: {p}")
        return p
    # newest run dir that actually contains rendered clips
    candidates = [d for d in RUNS.iterdir() if d.is_dir() and list(d.glob("goal_*.mp4"))]
    if not candidates:
        sys.exit(f"no runs with goal_*.mp4 under {RUNS}")
    return max(candidates, key=lambda d: d.stat().st_mtime)


# --------------------------------------------------------------------------- caption parsing
def _clip_num(mp4: Path) -> str:
    m = re.search(r"(\d+)", mp4.stem)
    return f"{int(m.group(1)):02d}" if m else "00"


def _parse_refined(text: str) -> dict:
    """Pull TITLE / CAPTION / HASHTAGS out of a REFINED_clip_NN.txt file."""
    lines = text.splitlines()
    out: dict = {}

    def section(header_re: str, stop_res: tuple[str, ...]) -> str:
        body, capturing = [], False
        for ln in lines:
            if re.match(header_re, ln, re.I):
                capturing = True
                continue
            if capturing:
                if any(re.match(s, ln, re.I) for s in stop_res):
                    break
                body.append(ln)
        return "\n".join(body).strip()

    stops = (r"^TITLE", r"^CAPTION", r"^HASHTAGS", r"^PIN-COMMENT", r"^ATTRIBUTION", r"^MOMENT", r"^SOURCE", r"^MATCH")
    out["title"] = section(r"^TITLE", stops).splitlines()[0].strip() if section(r"^TITLE", stops) else ""
    out["caption"] = section(r"^CAPTION", stops)
    out["hashtags"] = section(r"^HASHTAGS", stops)
    attr = [l for l in lines if l.upper().startswith("ATTRIBUTION")]
    out["attribution"] = attr[0].split(":", 1)[1].strip() if attr else ""
    return out


def build_meta(run: Path, mp4: Path, manifest: dict, guide_tags: dict) -> dict:
    num = _clip_num(mp4)
    refined = run / "posts" / f"REFINED_clip_{num}.txt"
    title = caption = hashtags = attribution = ""
    if refined.exists():
        r = _parse_refined(refined.read_text(encoding="utf-8"))
        title, caption, hashtags, attribution = r["title"], r["caption"], r["hashtags"], r["attribution"]
    # fallbacks from manifest / guide
    mfc = next((c for c in manifest.get("clips", []) if c.get("file") == mp4.name), {})
    if not title:
        title = mfc.get("title", mp4.stem)
    if not hashtags:
        hashtags = guide_tags.get(num, "#Shorts")
    if not attribution:
        attribution = mfc.get("attribution", "")

    tags = [t.lstrip("#") for t in re.findall(r"#\w+", hashtags)][:15]
    desc = "\n\n".join(x for x in [caption.strip(), hashtags.strip(), attribution.strip()] if x)
    if "#shorts" not in title.lower():
        title = f"{title} #Shorts"
    return {"file": mp4.name, "path": str(mp4), "title": title[:100],
            "description": desc[:4900], "tags": tags}


def load_guide_tags(run: Path) -> dict:
    g = run / "posts" / "POST_GUIDE.md"
    out: dict = {}
    if g.exists():
        num = None
        for ln in g.read_text(encoding="utf-8").splitlines():
            m = re.match(r"##\s*Clip\s*(\d+)", ln, re.I)
            if m:
                num = f"{int(m.group(1)):02d}"
            elif num and ln.strip().startswith("- Hashtags:"):
                out[num] = ln.split(":", 1)[1].strip()
    return out


# --------------------------------------------------------------------------- auth + upload
def get_credentials(token_file: Path):
    import os
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    if token_file.exists():
        creds = Credentials.from_authorized_user_file(str(token_file))
        if creds and creds.valid:
            return creds
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
            token_file.write_text(creds.to_json(), encoding="utf-8")
            return creds
    # interactive consent
    cid, csec = os.environ.get("YOUTUBE_CLIENT_ID"), os.environ.get("YOUTUBE_CLIENT_SECRET")
    if not cid or not csec:
        sys.exit("YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET missing in .env")
    from google_auth_oauthlib.flow import InstalledAppFlow
    cfg = {"installed": {"client_id": cid, "client_secret": csec,
                         "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                         "token_uri": "https://oauth2.googleapis.com/token",
                         "redirect_uris": ["http://localhost"]}}
    print("Opening browser for YouTube consent — pick your channel…")
    creds = InstalledAppFlow.from_client_config(cfg, SCOPES).run_local_server(
        port=0, prompt="consent", access_type="offline")
    token_file.write_text(creds.to_json(), encoding="utf-8")
    print(f"Saved token -> {token_file}")
    return creds


def upload_one(youtube, meta: dict, privacy: str) -> dict:
    from googleapiclient.http import MediaFileUpload
    body = {"snippet": {"title": meta["title"], "description": meta["description"],
                        "tags": meta["tags"], "categoryId": CATEGORY_ID},
            "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False}}
    media = MediaFileUpload(meta["path"], mimetype="video/mp4", resumable=True,
                            chunksize=4 * 1024 * 1024)
    req = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    resp, last = None, 0
    while resp is None:
        status, resp = req.next_chunk()
        if status and status.progress() * 100 - last >= 20:
            last = status.progress() * 100
            print(f"    …{last:.0f}%")
    vid = resp["id"]
    return {"video_id": vid, "url": f"https://www.youtube.com/shorts/{vid}"}


# --------------------------------------------------------------------------- main
def upload_all(run: Path, *, privacy: str = "private", go: bool = False,
               only: "int | None" = None, force: bool = False,
               token_file: "Path | None" = None) -> dict:
    """Upload every clip in a run dir to YouTube. Shared by the CLI and plan.py.

    Returns the run's `uploaded.json` ledger (clip filename -> {video_id, url,
    ...}). With go=False it prints what it WOULD post and uploads nothing. Clips
    already in the ledger are skipped unless force=True, so calling this twice
    never double-posts. Honours privacy (default private).
    """
    manifest = json.loads((run / "manifest.json").read_text("utf-8")) if (run / "manifest.json").exists() else {}
    guide_tags = load_guide_tags(run)
    mp4s = sorted(run.glob("goal_*.mp4")) or sorted(run.glob("clip_*.mp4"))
    if only is not None:
        mp4s = [m for m in mp4s if _clip_num(m) == f"{only:02d}"]
    if not mp4s:
        raise FileNotFoundError(f"no clips to upload in {run}")

    ledger_path = run / "uploaded.json"
    ledger = json.loads(ledger_path.read_text("utf-8")) if ledger_path.exists() else {}
    metas = [build_meta(run, m, manifest, guide_tags) for m in mp4s]

    print(f"\nRUN: {run.name}   ({len(metas)} clip(s))   privacy={privacy}   "
          f"mode={'UPLOAD' if go else 'DRY RUN'}\n" + "=" * 64)
    for m in metas:
        done = ledger.get(m["file"])
        print(f"\n[{m['file']}]" + (f"  ALREADY UPLOADED -> {done['url']}" if done and not force else ""))
        print(f"  title: {m['title']}")
        print(f"  tags : {', '.join(m['tags'])}")
        print(f"  desc : {m['description'].splitlines()[0] if m['description'] else ''}")
    print("\n" + "=" * 64)

    if not go:
        print("DRY RUN — nothing uploaded. Re-run with --go to upload "
              f"(privacy={privacy}). Add --privacy public when ready.")
        return ledger

    creds = get_credentials(token_file or DEFAULT_TOKEN)
    from googleapiclient.discovery import build
    youtube = build("youtube", "v3", credentials=creds)

    for m in metas:
        if ledger.get(m["file"]) and not force:
            print(f"skip {m['file']} (already uploaded)")
            continue
        print(f"\nUploading {m['file']} …")
        try:
            res = upload_one(youtube, m, privacy)
        except Exception as e:  # noqa: BLE001
            print(f"  FAILED: {e}")
            continue
        ledger[m["file"]] = {**res, "title": m["title"], "privacy": privacy, "ts": time.time()}
        ledger_path.write_text(json.dumps(ledger, indent=2), "utf-8")
        print(f"  ✅ {res['url']}")
        time.sleep(1)

    print(f"\nDone. Ledger: {ledger_path}")
    return ledger


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", help="run name or path (default: newest with clips)")
    ap.add_argument("--go", action="store_true", help="actually upload (default is a dry run)")
    ap.add_argument("--privacy", choices=["private", "unlisted", "public"], default="private")
    ap.add_argument("--only", type=int, help="upload only this clip number (e.g. 4)")
    ap.add_argument("--force", action="store_true", help="re-upload even if in ledger")
    ap.add_argument("--token-file", help="path to an existing youtube_token.json to reuse")
    a = ap.parse_args()

    run = resolve_run(a.run)
    upload_all(run, privacy=a.privacy, go=a.go, only=a.only, force=a.force,
               token_file=Path(a.token_file) if a.token_file else None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
