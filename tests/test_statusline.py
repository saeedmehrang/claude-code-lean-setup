""".claude/statusline.py: the context hints and the prompt-cache clock.

The module is not a package, so it is loaded by path.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / ".claude" / "statusline.py"
_spec = importlib.util.spec_from_file_location("claude_statusline", _PATH)
assert _spec is not None and _spec.loader is not None
statusline = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(statusline)

NOW = 1_800_000_000.0


def _data(*, pct: float = 5, tokens: int = 50_000, cache: object = None) -> dict:
    data: dict = {
        "model": {"display_name": "Opus"},
        "context_window": {"used_percentage": pct, "total_input_tokens": tokens},
    }
    if cache is not None:
        data["prompt_cache"] = cache
    return data


def _cache(left_s: float, ttl: str = "1h") -> dict:
    return {"warm": left_s > 0, "ttl": ttl, "expires_at": NOW + left_s}


def test_no_prompt_cache_means_no_clock() -> None:
    assert statusline.render(_data(), None, now=NOW) == "Opus · ctx 5%"


@pytest.mark.parametrize(
    "cache", ["x", {}, {"expires_at": "soon"}, {"expires_at": True}, {"expires_at": None}]
)
def test_unusable_prompt_cache_means_no_clock(cache: object) -> None:
    assert statusline.render(_data(cache=cache), None, now=NOW) == "Opus · ctx 5%"


def test_warm_cache_counts_down_in_minutes() -> None:
    line = statusline.render(_data(cache=_cache(42 * 60 + 30)), None, now=NOW)
    assert line == "Opus · ctx 5% · cache 42m"


def test_last_minute_shows_one_not_zero() -> None:
    line = statusline.render(_data(cache=_cache(20)), None, now=NOW)
    assert line.endswith("· cache 1m")


def test_large_context_near_expiry_says_idle_compact_due() -> None:
    data = _data(tokens=150_000, cache=_cache(10 * 60))
    line = statusline.render(data, None, idle_min=100_000, now=NOW)
    assert line.endswith("· cache 10m, idle-compact due")


def test_idle_compact_due_waits_for_the_last_fifteen_minutes() -> None:
    data = _data(tokens=150_000, cache=_cache(16 * 60))
    line = statusline.render(data, None, idle_min=100_000, now=NOW)
    assert line.endswith("· cache 16m")


def test_small_context_never_says_idle_compact_due() -> None:
    data = _data(tokens=99_999, cache=_cache(5 * 60))
    line = statusline.render(data, None, idle_min=100_000, now=NOW)
    assert line.endswith("· cache 5m")


def test_five_minute_ttl_never_says_idle_compact_due() -> None:
    # Overage drops the main conversation to the 5-minute TTL, where idle
    # compaction does not run.
    data = _data(tokens=300_000, cache=_cache(4 * 60, ttl="5m"))
    line = statusline.render(data, None, idle_min=100_000, now=NOW)
    assert line.endswith("· cache 4m")


def test_cold_large_context_suggests_compact() -> None:
    data = _data(tokens=300_000, cache=_cache(-1))
    line = statusline.render(data, None, idle_min=100_000, now=NOW)
    assert line.endswith("· cache cold: /compact <focus> before the next task")


def test_cold_small_context_just_says_cold() -> None:
    data = _data(tokens=20_000, cache=_cache(-3600))
    line = statusline.render(data, None, idle_min=100_000, now=NOW)
    assert line.endswith("· cache cold")


def test_clock_follows_the_context_hint() -> None:
    data = _data(pct=31, tokens=310_000, cache=_cache(30 * 60))
    line = statusline.render(data, 30, idle_min=100_000, now=NOW)
    assert line == "Opus · ctx 31% · auto-compact trigger 30% reached · cache 30m"


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, 200_000), ("100000", 100_000), ("50000", 100_000), ("250000", 250_000), ("x", 200_000)],
)
def test_idle_min_from_env(
    monkeypatch: pytest.MonkeyPatch, value: str | None, expected: int
) -> None:
    if value is None:
        monkeypatch.delenv("CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS", raising=False)
    else:
        monkeypatch.setenv("CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS", value)
    assert statusline._idle_min_from_env() == expected


def test_line_for_never_raises() -> None:
    assert statusline.line_for({"context_window": {"used_percentage": "bad"}}) == "ctx ?"
    assert statusline.line_for(None) == "? · ctx –"
