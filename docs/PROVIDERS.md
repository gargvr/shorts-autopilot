# Discovery providers — choosing what to clip

A **provider** answers one question each run: *what should we clip right now?* It returns a ranked list of **topics**; `plan.py` walks them in order and clips the first fresh, on-topic source it can find.

Set it in `channel.yaml`:

```yaml
discovery:
  provider: "youtube_trending"   # youtube_trending | sports | seeds
```

## youtube_trending (default, niche-agnostic)

Clips the most-viewed *recent* uploads matching your `channel.keywords`. Works for any topic — tech, gaming, music, news, comedy, finance. No title gate; it trusts keyword + recency + view count.

```yaml
channel:
  keywords: ["AI news", "LLM explained", "new AI tools"]
discovery:
  provider: "youtube_trending"
  lookback_days: 12
  per_topic: 6
```

Tips: 3–8 specific keywords beat one broad one. "iPhone 18 camera test" finds better source material than "phones".

## sports (fixture-driven)

Pulls the day's matches from TheSportsDB's free endpoint (no key) and builds a priority plan around them: the match that just finished → its star player → reactions → ratings → previews of what's next. This tracks what people search for right around a match.

```yaml
discovery:
  provider: "sports"
  sports:
    leagues: ["World Cup", "Champions League", "Premier League"]
    stars:                # optional team → marquee player hints
      Argentina: "Messi"
      France: "Mbappe"
```

Topics tagged `highlights` use the audio-peak pipeline (goals); the rest (interviews, reactions, previews) use the speech pipeline. With `clips.pipeline: auto` this routing is automatic.

## seeds (exact control)

Only clips the topics you list. Best for evergreen channels or tight editorial control.

```yaml
discovery:
  provider: "seeds"
  seeds:
    - "iPhone 18 review"
    - "best mechanical keyboard 2026"
```

## Write your own

A provider is a module in `clips_auto/providers/` exposing `topics_for(cfg, date) -> list[Topic]`. Build topics with the helper:

```python
# clips_auto/providers/my_provider.py
from clips_auto.providers.base import mk_topic

def topics_for(cfg: dict, date=None) -> list:
    lo, hi = cfg["discovery"]["min_source_sec"], cfg["discovery"]["max_source_sec"]
    return [
        mk_topic("custom", "query to search", "human label",
                 must_include=["word", "that", "must", "be", "in", "title"],
                 min_sec=lo, max_sec=hi),
    ]
```

A **Topic** is `{kind, query, match, must_include, min_sec, max_sec}`:
- `query` — what to search YouTube for.
- `must_include` — every phrase here must appear in a candidate's title to count as on-topic (empty = trust keyword + recency).
- `kind` — under `pipeline: auto`, the kind `highlights` routes to the audio-peak renderer; anything else uses speech.

Register it in `clips_auto/providers/__init__.py`:

```python
_PROVIDERS = {
    "youtube_trending": "clips_auto.providers.youtube_trending",
    "sports": "clips_auto.providers.sports",
    "seeds": "clips_auto.providers.seeds",
    "my_provider": "clips_auto.providers.my_provider",   # add this
}
```

Then set `discovery.provider: "my_provider"`. Test it offline with `python clips_auto/plan.py --explain --provider my_provider`.
