"""
cost — optional, best-effort API-spend accounting.

In the original product these helpers wrote a row to a Postgres `api_calls`
table per LLM/Whisper call. The open-source pipeline is database-free, so:

  * `llm_cost(...)` still computes an estimated USD cost from a small price
    table (handy if you want to print or log per-run spend), and
  * `log_api_call(...)` is a no-op by default.

Both are only ever called from inside `try/except` in the stages and only when
a DB connection is passed, so the autopilot path (conn=None) never touches them.
Wire `log_api_call` up to your own sink if you want persistent cost tracking.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

log = logging.getLogger(__name__)

# USD per 1K tokens (input, output). Rough, edit to match current pricing.
_PRICES: dict[str, tuple[float, float]] = {
    "gpt-4o": (0.0025, 0.01),
    "gpt-4o-mini": (0.00015, 0.0006),
}


@dataclass
class Cost:
    cost_usd: float


def llm_cost(model: str, prompt_tokens: int, completion_tokens: int) -> Cost:
    """Estimated USD cost for one chat completion. Unknown model -> 0.0."""
    pin, pout = _PRICES.get(model, (0.0, 0.0))
    usd = (prompt_tokens / 1000.0) * pin + (completion_tokens / 1000.0) * pout
    return Cost(cost_usd=round(usd, 6))


def log_api_call(conn=None, **fields) -> None:  # noqa: ANN003 - flexible by design
    """No-op sink. Override/replace to persist spend. Never raises."""
    try:
        log.debug("api_call %s", {k: fields[k] for k in ("service", "model", "cost_usd") if k in fields})
    except Exception:  # pragma: no cover - logging must never break a job
        pass
