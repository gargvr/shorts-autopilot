"""seeds — only clip from the explicit topics listed in config (discovery.seeds).

The most controlled provider: you list exact topics, the engine finds the best
recent source for each. Good for evergreen channels or tight editorial control.
"""
from __future__ import annotations

from clips_auto.providers.base import mk_topic, salient_words


def topics_for(cfg: dict, date: "str | None" = None) -> list:
    disc = cfg["discovery"]
    lo, hi = disc["min_source_sec"], disc["max_source_sec"]
    topics = []
    for s in (disc.get("seeds") or []):
        if not s:
            continue
        topics.append(mk_topic("seed", s, s, must_include=salient_words(s, 1),
                               min_sec=lo, max_sec=hi))
    return topics
