"""Shared helpers for discovery providers."""
from __future__ import annotations

import re


def mk_topic(kind: str, query: str, match: str, *, must_include=None,
             min_sec: int = 120, max_sec: int = 900) -> dict:
    """Build a Topic dict in the shape plan.py expects.

    must_include: words/phrases that should appear in a candidate's title for it
    to count as on-topic. Empty list = no title gate (trust keyword + recency).
    """
    return {
        "kind": kind,
        "query": query,
        "match": match,
        "must_include": list(must_include or []),
        "min_sec": int(min_sec),
        "max_sec": int(max_sec),
    }


def salient_words(text: str, n: int = 1, min_len: int = 4) -> list:
    """The n longest word-ish tokens in `text` (handy for a light title gate)."""
    words = re.findall(r"[A-Za-z]{%d,}" % min_len, text or "")
    words.sort(key=len, reverse=True)
    return words[:n]
