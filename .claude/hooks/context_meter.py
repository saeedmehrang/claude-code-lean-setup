"""Tell the model how full its own context is.

A session cannot see its own context size: the status line shows it to the
user, not to the model, and a compaction can land mid-turn unnoticed. This
hook reads the session transcript every hook receives (``transcript_path``),
takes the API usage of the last main-thread assistant entry, and adds one
line to the model's context:

    context-meter: ~105k tokens in context, 35% of the ~300k auto-compact trigger.

The figure is input + cache read + cache write tokens of that response, which
is the prompt the model last saw. It is an approximation: it lags by the
current turn's new text and leaves out that response's own output, so it can
differ from the status line's percent by a few points. After a compaction it
prints nothing until the first post-compaction response carries usage, since
the last usage before the boundary is the old, larger figure. Inside a
subagent (the payload carries ``agent_id``) it prints nothing: the
transcript and session id there are the parent's.

It runs on two events (wired in .claude/settings.json):

* ``UserPromptSubmit``: every prompt, so each turn starts with a fresh
  figure.
* ``PostToolUse``: only when the figure has crossed into a new 50k band since
  the last line it emitted for this session, so a long autonomous turn hears
  about growth a few times, not on every tool call. The last band is kept in
  a small per-session file under the temp directory.

Stdlib only. It never fails a tool call or a prompt: any error, a missing
transcript or a transcript with no usage yet prints nothing and exits 0.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

# Read at most this much from the end of the transcript; the last assistant
# entry is near the end, and transcripts can run to hundreds of megabytes.
TAIL_BYTES = 4 * 1024 * 1024

BAND = 50_000

# The auto-compact trigger: CLAUDE_AUTOCOMPACT_PCT_OVERRIDE percent of the
# auto-compact window, which on a 1M-context model is 1M.
# The window is assumed, not read: the transcript's model name does not say
# which window a session runs with. CONTEXT_METER_WINDOW overrides it for a
# smaller model.
WINDOW_DEFAULT = 1_000_000
PCT_DEFAULT = 30

# From this share of the trigger the line adds a hint.
HINT_SHARE = 0.8


def last_context_tokens(path: str, tail_bytes: int = TAIL_BYTES) -> int | None:
    """Context tokens of the last main-thread assistant entry, or None."""
    try:
        with Path(path).open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - tail_bytes))
            chunk = fh.read()
    except OSError:
        return None
    # A first line cut by the seek fails to parse and is skipped below.
    for raw in reversed(chunk.split(b"\n")):
        if b'"usage"' not in raw and b"compact_boundary" not in raw:
            continue
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        if entry.get("type") == "system" and entry.get("subtype") == "compact_boundary":
            # Everything older is the pre-compaction context.
            return None
        if entry.get("type") != "assistant":
            continue
        if entry.get("isSidechain"):
            continue
        message = entry.get("message")
        usage = message.get("usage") if isinstance(message, dict) else None
        if not isinstance(usage, dict):
            continue
        total = 0
        for key in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
            value = usage.get(key)
            if isinstance(value, int) and value > 0:
                total += value
        if total:
            return total
    return None


def trigger_tokens(env: dict[str, str]) -> int:
    def _int(name: str, default: int) -> int:
        try:
            value = int(env.get(name, ""))
        except ValueError:
            return default
        return value if value > 0 else default

    pct = min(_int("CLAUDE_AUTOCOMPACT_PCT_OVERRIDE", PCT_DEFAULT), 100)
    return _int("CONTEXT_METER_WINDOW", WINDOW_DEFAULT) * pct // 100


def line_for(tokens: int, trigger: int) -> str:
    share = tokens / trigger
    text = (
        f"context-meter: ~{round(tokens / 1000)}k tokens in context, "
        f"{round(share * 100)}% of the ~{round(trigger / 1000)}k auto-compact trigger."
    )
    if share >= HINT_SHARE:
        text += (
            " Auto-compaction is near: checkpoint ids, approvals and the next"
            " step to memory now, or suggest a focused /compact to the user."
        )
    return text


def _state_file(session_id: str) -> Path:
    safe = "".join(c for c in session_id if c.isalnum() or c in "-_")[:80] or "unknown"
    return Path(tempfile.gettempdir()) / "claude-context-meter" / safe


def band_changed(session_id: str, tokens: int) -> bool:
    """True, and record the band, if tokens sit in a new band for the session."""
    band = tokens // BAND
    path = _state_file(session_id)
    try:
        last = int(path.read_text().strip())
    except (OSError, ValueError):
        last = None
    if last == band:
        return False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(band))
    except OSError:
        pass
    return True


def run(stdin_text: str, env: dict[str, str]) -> str:
    """The hook's stdout for one payload ("" for nothing)."""
    try:
        data = json.loads(stdin_text)
    except ValueError:
        return ""
    if not isinstance(data, dict) or data.get("agent_id"):
        return ""
    path = data.get("transcript_path")
    event = data.get("hook_event_name")
    if not isinstance(path, str) or event not in ("UserPromptSubmit", "PostToolUse"):
        return ""
    tokens = last_context_tokens(path)
    if tokens is None:
        return ""
    session = str(data.get("session_id") or "unknown")
    changed = band_changed(session, tokens)
    if event == "PostToolUse" and not changed:
        return ""
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": event,
                "additionalContext": line_for(tokens, trigger_tokens(env)),
            }
        }
    )


def main() -> None:
    try:
        out = run(sys.stdin.read(), dict(os.environ))
    except Exception:  # noqa: BLE001 — a meter must never break a session
        out = ""
    if out:
        sys.stdout.write(out + "\n")


if __name__ == "__main__":
    main()
