"""Claude Code status line: model, context use, compaction hints, cache clock.

Reads the status-line JSON on stdin and prints one line. From 20% context
use it suggests a focused manual ``/compact``; at or past the auto-compact
trigger (``CLAUDE_AUTOCOMPACT_PCT_OVERRIDE``, set in .claude/settings.json) it
says the trigger was reached — not that a compaction is coming, which it
cannot know.

The cache clock reads ``prompt_cache.expires_at`` and counts down to it;
settings.json's ``refreshInterval`` re-runs this while the session is idle,
so the clock moves without a new message. Built-in idle compaction compacts
a session at or over ``CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS`` shortly before a
1-hour cache expires, but only if the machine stays awake, and never on the
5-minute TTL (overage). When the clock runs out on a large context anyway,
it says so: the next message re-caches the whole context, so a
``/compact <focus>`` is worth doing first.

settings.json does not run this file by path: the docs do not promise
``CLAUDE_PROJECT_DIR`` to a status-line command, so its one-liner finds this
directory from that variable or the payload's ``workspace.project_dir`` and
calls ``line_for``.

Stdlib only, and it never raises: a broken status line is noise, not a gate.
"""

from __future__ import annotations

import json
import os
import sys
import time

# Ten points under the 30% auto-compact trigger, so a focused manual
# /compact has room to happen first.
WARN_PCT = 20

# Claude Code's own default and floor for CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS.
IDLE_MIN_DEFAULT = 200_000
IDLE_MIN_FLOOR = 100_000

# How long before a 1-hour cache expires the clock says idle compaction is
# due: the docs promise only "about an hour" idle.
IDLE_SOON_S = 15 * 60


def cache_clock(data: dict, idle_min: int, now: float) -> str:
    """The cache suffix, or "" when the payload carries no usable clock."""
    cache = data.get("prompt_cache")
    if not isinstance(cache, dict):
        return ""
    expires = cache.get("expires_at")
    if not isinstance(expires, (int, float)) or isinstance(expires, bool):
        return ""
    tokens = (data.get("context_window") or {}).get("total_input_tokens") or 0
    big = isinstance(tokens, (int, float)) and tokens >= idle_min
    left = expires - now
    if left <= 0:
        if big:
            return " · cache cold: /compact <focus> before the next task"
        return " · cache cold"
    minutes = max(1, int(left // 60))
    if cache.get("ttl") == "1h" and big and left <= IDLE_SOON_S:
        return f" · cache {minutes}m, idle-compact due"
    return f" · cache {minutes}m"


def render(
    data: dict,
    trigger: int | None,
    idle_min: int = IDLE_MIN_DEFAULT,
    now: float | None = None,
) -> str:
    clock = cache_clock(data, idle_min, time.time() if now is None else now)
    return _context_part(data, trigger) + clock


def _context_part(data: dict, trigger: int | None) -> str:
    model = (data.get("model") or {}).get("display_name") or "?"
    used = (data.get("context_window") or {}).get("used_percentage")
    if used is None:
        return f"{model} · ctx –"
    pct = round(float(used))
    line = f"{model} · ctx {pct}%"
    if trigger is not None and pct >= trigger:
        return f"{line} · auto-compact trigger {trigger}% reached"
    if pct >= WARN_PCT:
        suffix = f" (auto at {trigger}%)" if trigger is not None else ""
        return f"{line} · consider /compact <focus>{suffix}"
    return line


def _trigger_from_env() -> int | None:
    try:
        return int(os.environ["CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"])
    except (KeyError, ValueError):
        return None


def _idle_min_from_env() -> int:
    try:
        value = int(os.environ["CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS"])
    except (KeyError, ValueError):
        return IDLE_MIN_DEFAULT
    return max(value, IDLE_MIN_FLOOR)


def line_for(data: object) -> str:
    try:
        return render(
            data if isinstance(data, dict) else {},
            _trigger_from_env(),
            _idle_min_from_env(),
        )
    except Exception:  # noqa: BLE001 — a status line must never crash
        return "ctx ?"


def main() -> None:
    try:
        data = json.load(sys.stdin)
    except Exception:  # noqa: BLE001 — a status line must never crash
        print("ctx ?")
        return
    print(line_for(data))


if __name__ == "__main__":
    main()
