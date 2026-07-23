"""
config — load the channel/niche settings that drive the whole pipeline.

One small YAML file describes the channel: its name, niche, the keywords that
define "your content", which discovery provider to use, how to clip, and how to
post. Every stage (plan -> discover -> clip -> caption -> upload) reads from
here, so the SAME engine works for any channel by editing one file.

Resolution order for the config path:
  1. $SHORTS_CONFIG                 (explicit path)
  2. <repo>/channel.yaml | .yml     (your real, gitignored config)
  3. <repo>/config.yaml
  4. <repo>/config.example.yaml     (the committed sample, so things still run)
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent

DEFAULTS: dict = {
    "channel": {
        "name": "My Channel",
        "niche": "general",
        "keywords": [],
        "language": "en",
        "region": "US",
    },
    "discovery": {
        "provider": "youtube_trending",   # youtube_trending | sports | seeds
        "lookback_days": 12,
        "per_topic": 6,
        "min_source_sec": 120,
        "max_source_sec": 900,
        "sports": {"leagues": ["World Cup"], "stars": {}},
        "seeds": [],
    },
    "clips": {
        "pipeline": "auto",               # auto | highlights | talking
        "max_per_source": 6,
        "music_bed": "",
    },
    "captions": {
        "font":      "DejaVu Sans",
        "font_size": 78,
        "margin_v":  560,
    },
    "post": {
        "mode": "auto",                   # auto (upload) | manual (write files only)
        "privacy": "private",             # private | unlisted | public
        "title_suffix": "#Shorts",
        "base_hashtags": ["#Shorts"],
        "pin_comment": "What do you think? 👇",
        "category_id": "24",
    },
}


def _deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def config_path() -> "Path | None":
    env = os.environ.get("SHORTS_CONFIG")
    if env and Path(env).exists():
        return Path(env)
    for name in ("channel.yaml", "channel.yml", "config.yaml",
                 "config.json", "config.example.yaml"):
        p = _ROOT / name
        if p.exists():
            return p
    return None


def _parse(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".json":
        return json.loads(text) or {}
    try:
        import yaml  # type: ignore
    except ImportError as e:  # pragma: no cover
        raise RuntimeError(
            "PyYAML is required to read a YAML config. Run "
            "`pip install pyyaml`, or use a .json config instead."
        ) from e
    return yaml.safe_load(text) or {}


def load_config(path: "str | os.PathLike | None" = None) -> dict:
    """Return DEFAULTS deep-merged with the user's config (if any)."""
    p = Path(path) if path else config_path()
    user = _parse(p) if p else {}
    cfg = _deep_merge(DEFAULTS, user)
    cfg["_config_path"] = str(p) if p else None
    return cfg


if __name__ == "__main__":
    import sys
    print(json.dumps(load_config(sys.argv[1] if len(sys.argv) > 1 else None), indent=2))
