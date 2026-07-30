import json
import sys
import types

import clips_auto.plan as plan


def _use_temp_ledger(monkeypatch, tmp_path):
    state_dir = tmp_path / "state"
    ledger = state_dir / "seen_sources.json"
    monkeypatch.setattr(plan, "STATE_DIR", state_dir)
    monkeypatch.setattr(plan, "LEDGER", ledger)
    return ledger


def test_load_ledger_returns_empty_dict_when_missing(monkeypatch, tmp_path):
    _use_temp_ledger(monkeypatch, tmp_path)

    assert plan._load_ledger() == {}


def test_load_ledger_handles_empty_or_corrupt_file(monkeypatch, tmp_path):
    ledger_path = _use_temp_ledger(monkeypatch, tmp_path)
    ledger_path.parent.mkdir(parents=True)

    ledger_path.write_text("", encoding="utf-8")
    assert plan._load_ledger() == {}

    ledger_path.write_text("{not-json", encoding="utf-8")
    assert plan._load_ledger() == {}


def test_remember_creates_ledger_file(monkeypatch, tmp_path):
    ledger_path = _use_temp_ledger(monkeypatch, tmp_path)

    ledger = {}
    plan._remember(ledger, "video-1", title="Source title", url="https://example.com/video")

    saved = json.loads(ledger_path.read_text(encoding="utf-8"))
    assert saved["video-1"]["title"] == "Source title"
    assert saved["video-1"]["url"] == "https://example.com/video"
    assert "clipped_at" in saved["video-1"]


def test_discover_source_skips_seen_sources_and_accepts_fresh(monkeypatch):
    fake_discover = types.ModuleType("clips_auto.discover")

    def fake_search(*args, **kwargs):
        return [
            {
                "video_id": "seen",
                "title": "Seen source",
                "url": "https://example.com/seen",
                "views": 10,
            },
            {
                "video_id": "fresh",
                "title": "Fresh source",
                "url": "https://example.com/fresh",
                "views": 20,
            },
        ]

    fake_discover.search = fake_search
    monkeypatch.setitem(sys.modules, "clips_auto.discover", fake_discover)

    cfg = {
        "discovery": {
            "min_source_sec": 120,
            "max_source_sec": 900,
            "lookback_days": 12,
            "per_topic": 6,
        },
        "channel": {"region": "US"},
    }
    topics = [{"kind": "talking", "query": "topic", "must_include": [], "min_sec": 120, "max_sec": 900}]

    picked = plan.discover_source(cfg, topics, {"seen": {}}, force=False)

    assert picked is not None
    _, candidate = picked
    assert candidate["video_id"] == "fresh"
