"""
make_post — turn a run's manifest.json into ready-to-paste post files.

For each clip it writes posts/clip_NN_<slug>.txt with: an on-screen hook, a
YouTube Shorts title+description, an Instagram/TikTok caption, a hashtag set,
and a pin-comment to seed engagement. Also writes posts/POST_GUIDE.md.

The caption/hook in manifest.json is used as the base; hashtags are built from a
topic map plus salient title words. Conversion-oriented: hook first, one debate
question (drives comments), tight hashtag set.

    python clips_auto/make_post.py --run wc2026
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

RUNS = Path(__file__).resolve().parent / "runs"

# Broad, always-on tags by topic + per-topic boosters keyed on title words.
BASE = {
    "football": ["#football", "#soccer", "#shorts", "#footballshorts", "#footballreels"],
}
BOOSTERS = {
    "worldcup": "#WorldCup2026", "world cup": "#WorldCup2026", "fifa": "#FIFA",
    "england": "#England", "tuchel": "#Tuchel", "trent": "#Trent",
    "alexander": "#TrentAlexanderArnold", "maguire": "#Maguire",
    "penalty": "#Penalty", "goal": "#Goals", "messi": "#Messi", "ronaldo": "#Ronaldo",
}


def _slug(t: str, n: int = 28) -> str:
    return (re.sub(r"[^a-zA-Z0-9]+", "-", t).strip("-")[:n] or "clip").lower()


def _hashtags(*texts: str, topic: str = "football", limit: int = 10) -> list[str]:
    tags: list[str] = []
    blob = " ".join(texts).lower()
    for key, tag in BOOSTERS.items():
        if key in blob and tag not in tags:
            tags.append(tag)
    for t in BASE.get(topic, BASE["football"]):
        if t not in tags:
            tags.append(t)
    return tags[:limit]


def build(run: str, topic: str = "football") -> Path:
    run_dir = RUNS / run
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    posts = run_dir / "posts"
    posts.mkdir(exist_ok=True)
    guide = [f"# Post guide — {manifest.get('source_title','')}", ""]

    for c in manifest["clips"]:
        title, cap = c["title"], c.get("suggested_caption", "")
        tags = _hashtags(title, cap, c.get("transcript_line", ""), topic=topic)
        tagline = " ".join(tags)
        slug = _slug(title)
        body = f"""CLIP {c['rank']:02d}  —  {c['file']}  ({c.get('duration_sec','?')}s, 1080x1920)
SOURCE: {c.get('source_title','')}
        {c.get('source_url','')}

ON-SCREEN HOOK (first 1s):  {title}

▶ YOUTUBE SHORTS
Title: {title} #Shorts
Description:
{cap}
{tagline}

▶ INSTAGRAM REELS / TIKTOK
{cap}
.
{tagline}

PIN-COMMENT: {('What do you think? 👇')}
ATTRIBUTION: {c.get('attribution','')}
"""
        (posts / f"clip_{c['rank']:02d}_{slug}.txt").write_text(body, encoding="utf-8")
        guide += [f"## Clip {c['rank']:02d} — {title}",
                  f"- File: `{c['file']}`  ·  {c.get('duration_sec','?')}s",
                  f"- Caption: {cap}",
                  f"- Hashtags: {tagline}", ""]

    (posts / "POST_GUIDE.md").write_text("\n".join(guide), encoding="utf-8")
    return posts


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--run", required=True, help="run folder under clips_auto/runs/")
    p.add_argument("--topic", default="football")
    a = p.parse_args()
    out = build(a.run, a.topic)
    print(f"wrote {len(list(out.glob('clip_*.txt')))} post files -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
