"""youtube_trending — the niche-agnostic default.

Clip the most-viewed RECENT uploads that match the channel's keywords. Works for
any topic (tech, gaming, music, news, comedy, …). It relies on keyword + recency
(plan.py restricts to recent uploads and sorts by views) rather than a hard
title gate, so a single keyword list is all you need to point it at a new niche.
"""
from __future__ import annotations

from clips_auto.providers.base import mk_topic


def topics_for(cfg: dict, date: "str | None" = None) -> list:
    ch = cfg["channel"]
    disc = cfg["discovery"]
    keywords = [k for k in (ch.get("keywords") or []) if k] or [ch.get("niche") or ""]
    lo, hi = disc["min_source_sec"], disc["max_source_sec"]
    topics = []
    for kw in keywords:
        if not kw:
            continue
        topics.append(mk_topic("trending", kw, kw, must_include=[], min_sec=lo, max_sec=hi))
    return topics
