"""
Stage 0 — discover source videos via the YouTube Data API.

Given a topic query, returns a ranked list of long-form videos that are good
raw material for the speech-driven clip pipeline (it transcribes, picks talking
moments, tracks the active speaker, and burns word captions — so interviews /
podcasts / pressers / analysis clip far better than highlights or gameplay).

Uses YOUTUBE_API_KEY from .env. Read-only; no downloads happen here.

CLI:
    python clips_auto/discover.py --query "World Cup 2026 reaction" --after 2026-05-15
    python clips_auto/discover.py --query "FIFA podcast" --min-sec 240 --max-sec 1200 --json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

from dotenv import load_dotenv

_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(_ROOT / ".env")

_API = "https://www.googleapis.com/youtube/v3"
_ISO_DUR = re.compile(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?")


def _get(path: str, params: dict) -> dict:
    key = os.environ.get("YOUTUBE_API_KEY")
    if not key:
        raise RuntimeError("YOUTUBE_API_KEY is not set in the environment / .env.")
    params = {**params, "key": key}
    url = f"{_API}/{path}?{urllib.parse.urlencode(params)}"
    with urllib.request.urlopen(url, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _iso_to_sec(iso: str) -> int:
    m = _ISO_DUR.match(iso or "")
    if not m:
        return 0
    h, mn, s = (int(x) if x else 0 for x in m.groups())
    return h * 3600 + mn * 60 + s


def search(
    query: str,
    *,
    max_results: int = 10,
    min_sec: int = 180,
    max_sec: int = 1200,
    order: str = "viewCount",
    region: str = "US",
    published_after: str | None = None,
) -> list[dict]:
    """Return ranked candidate videos for `query`.

    Two-hop: search.list (cheap, gives ids) -> videos.list (duration, stats,
    license). Filtered to [min_sec, max_sec] so downloads + Whisper stay cheap
    and the source is long enough to mine several distinct moments from.

    `published_after` (RFC-3339, e.g. "2026-05-15T00:00:00Z") restricts to
    recent uploads — use it for currently-relevant content.
    """
    params = {
        "part": "snippet",
        "q": query,
        "type": "video",
        "maxResults": 50,
        "order": order,
        "videoEmbeddable": "true",
        "relevanceLanguage": "en",
        "regionCode": region,
        "videoDuration": "medium",  # 4-20 min; tightened with min/max below
    }
    if published_after:
        params["publishedAfter"] = published_after
    sr = _get("search", params)
    ids = [it["id"]["videoId"] for it in sr.get("items", []) if it.get("id", {}).get("videoId")]
    if not ids:
        return []

    vr = _get(
        "videos",
        {"part": "contentDetails,statistics,status,snippet", "id": ",".join(ids[:50])},
    )

    rows: list[dict] = []
    for v in vr.get("items", []):
        dur = _iso_to_sec(v.get("contentDetails", {}).get("duration", ""))
        if not (min_sec <= dur <= max_sec):
            continue
        sn = v.get("snippet", {})
        stt = v.get("statistics", {})
        rows.append(
            {
                "video_id": v["id"],
                "url": f"https://www.youtube.com/watch?v={v['id']}",
                "title": sn.get("title", ""),
                "channel": sn.get("channelTitle", ""),
                "duration_sec": dur,
                "views": int(stt.get("viewCount", 0) or 0),
                "likes": int(stt.get("likeCount", 0) or 0),
                "license": v.get("status", {}).get("license", "youtube"),
                "published": sn.get("publishedAt", ""),
            }
        )

    rows.sort(key=lambda r: r["views"], reverse=True)
    return rows[:max_results]


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Discover YouTube source videos for the clip pipeline")
    p.add_argument("--query", default="interview", help="search query (bias toward talking-head content)")
    p.add_argument("--max", type=int, default=10, dest="max_results")
    p.add_argument("--min-sec", type=int, default=180)
    p.add_argument("--max-sec", type=int, default=1200)
    p.add_argument("--order", default="viewCount", choices=["viewCount", "relevance", "rating", "date"])
    p.add_argument("--after", default=None, help="only uploads after this date (YYYY-MM-DD or RFC-3339)")
    p.add_argument("--cc-only", action="store_true", help="keep only Creative-Commons licensed videos")
    p.add_argument("--json", action="store_true", help="emit JSON instead of a table")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    a = _parse_args(argv)
    after = a.after
    if after and len(after) == 10:
        after = f"{after}T00:00:00Z"
    rows = search(a.query, max_results=max(a.max_results * 2, a.max_results),
                  min_sec=a.min_sec, max_sec=a.max_sec, order=a.order, published_after=after)
    if a.cc_only:
        rows = [r for r in rows if r["license"] == "creativeCommon"]
    rows = rows[: a.max_results]
    if a.json:
        print(json.dumps(rows, indent=2))
        return 0
    if not rows:
        print("No candidates found.", file=sys.stderr)
        return 1
    for i, r in enumerate(rows):
        m, s = divmod(r["duration_sec"], 60)
        cc = " [CC]" if r["license"] == "creativeCommon" else ""
        print(f"{i:>2}. {r['views']:>12,} views  {m:>2}:{s:02d}  {r['title'][:58]}{cc}")
        print(f"      {r['channel']}  —  {r['url']}  ({r['published'][:10]})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
