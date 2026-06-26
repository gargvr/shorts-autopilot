"""Pluggable "what should we clip right now?" providers.

Each provider exposes ``topics_for(cfg, date) -> list[Topic]`` where a Topic is a
dict: {kind, query, match, must_include, min_sec, max_sec}. plan.py walks the
returned topics in order and clips the first fresh, on-topic source it finds.

Add your own by dropping a module in this package and registering it below.
"""
from __future__ import annotations

from importlib import import_module
from typing import Callable

_PROVIDERS = {
    "youtube_trending": "clips_auto.providers.youtube_trending",
    "sports": "clips_auto.providers.sports",
    "seeds": "clips_auto.providers.seeds",
}


def get_provider(name: str) -> Callable:
    mod_path = _PROVIDERS.get((name or "").strip().lower())
    if not mod_path:
        raise ValueError(
            f"Unknown discovery provider {name!r}. "
            f"Choose one of: {', '.join(_PROVIDERS)}."
        )
    return import_module(mod_path).topics_for
