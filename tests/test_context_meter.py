""".claude/hooks/context_meter.py: the model's own context-size line.

The module is not a package, so it is loaded by path, and the
settings wiring is read from the committed .claude/settings.json. The state
directory is redirected to a temp dir per test.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_PATH = _ROOT / ".claude" / "hooks" / "context_meter.py"
_spec = importlib.util.spec_from_file_location("claude_context_meter", _PATH)
assert _spec is not None and _spec.loader is not None
meter = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(meter)


@pytest.fixture(autouse=True)
def _own_tempdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(meter.tempfile, "gettempdir", lambda: str(tmp_path / "t"))


def _assistant(inp: int, read: int, write: int, *, side: bool = False) -> dict:
    return {
        "type": "assistant",
        "isSidechain": side,
        "message": {
            "usage": {
                "input_tokens": inp,
                "cache_read_input_tokens": read,
                "cache_creation_input_tokens": write,
                "output_tokens": 999_999,
            }
        },
    }


def _transcript(tmp_path: Path, *entries: object, raw: str = "") -> str:
    path = tmp_path / "t.jsonl"
    body = "".join(json.dumps(e) + "\n" for e in entries) + raw
    path.write_text(body)
    return str(path)


def _payload(path: str, event: str = "UserPromptSubmit", session: str = "s1") -> str:
    return json.dumps({"hook_event_name": event, "session_id": session, "transcript_path": path})


def _context(out: str) -> str:
    return json.loads(out)["hookSpecificOutput"]["additionalContext"]


ENV = {"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "30"}


# --- reading the transcript -------------------------------------------------


def test_the_figure_is_input_plus_cache_read_plus_cache_write(tmp_path: Path) -> None:
    path = _transcript(tmp_path, _assistant(4, 100_000, 150))
    assert meter.last_context_tokens(path) == 100_154


def test_the_last_assistant_entry_wins(tmp_path: Path) -> None:
    entries = (_assistant(1, 200_000, 0), {"type": "user"}, _assistant(1, 50_000, 0))
    path = _transcript(tmp_path, *entries)
    assert meter.last_context_tokens(path) == 50_001


def test_a_subagent_entry_is_skipped(tmp_path: Path) -> None:
    path = _transcript(tmp_path, _assistant(1, 90_000, 0), _assistant(1, 5_000, 0, side=True))
    assert meter.last_context_tokens(path) == 90_001


def test_bad_lines_and_non_assistant_usage_are_skipped(tmp_path: Path) -> None:
    other = {"type": "user", "message": {"usage": {"input_tokens": 7}}}
    path = _transcript(tmp_path, _assistant(1, 80_000, 0), other, raw='{"usage": broken\n')
    assert meter.last_context_tokens(path) == 80_001


def test_only_the_tail_is_read(tmp_path: Path) -> None:
    filler = {"type": "user", "pad": "x" * 2000}
    path = _transcript(tmp_path, _assistant(1, 70_000, 0), *[filler] * 20)
    assert meter.last_context_tokens(path, tail_bytes=10_000) is None
    assert meter.last_context_tokens(path, tail_bytes=10_000_000) == 70_001


@pytest.mark.parametrize("entries", [[], [{"type": "user"}], [_assistant(0, 0, 0)]])
def test_no_usage_gives_none(tmp_path: Path, entries: list[object]) -> None:
    assert meter.last_context_tokens(_transcript(tmp_path, *entries)) is None


def test_a_missing_transcript_gives_none(tmp_path: Path) -> None:
    assert meter.last_context_tokens(str(tmp_path / "nope.jsonl")) is None


_BOUNDARY = {
    "type": "system",
    "subtype": "compact_boundary",
    "compactMetadata": {"preTokens": 200_000},
}


def test_a_compaction_boundary_hides_the_pre_compaction_figure(tmp_path: Path) -> None:
    # A large figure before the boundary, and the next reply not landed yet.
    path = _transcript(tmp_path, _assistant(1, 199_999, 0), _BOUNDARY, {"type": "user"})
    assert meter.last_context_tokens(path) is None
    assert meter.run(_payload(path), ENV) == ""


def test_the_first_reply_after_a_compaction_is_read(tmp_path: Path) -> None:
    path = _transcript(tmp_path, _assistant(1, 199_999, 0), _BOUNDARY, _assistant(3, 95_900, 0))
    assert meter.last_context_tokens(path) == 95_903


# --- the trigger and the line -----------------------------------------------


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "30"}, 300_000),
        ({}, 300_000),
        ({"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "junk"}, 300_000),
        ({"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "50"}, 500_000),
        ({"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "150"}, 1_000_000),
        ({"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "80", "CONTEXT_METER_WINDOW": "200000"}, 160_000),
        ({"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "0"}, 300_000),
        ({"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "-5"}, 300_000),
        ({"CONTEXT_METER_WINDOW": "0"}, 300_000),
        ({"CONTEXT_METER_WINDOW": "-1"}, 300_000),
    ],
)
def test_the_trigger(env: dict[str, str], expected: int) -> None:
    assert meter.trigger_tokens(env) == expected


def test_the_line_below_the_hint_share() -> None:
    line = meter.line_for(156_000, 300_000)
    assert line == (
        "context-meter: ~156k tokens in context, 52% of the ~300k auto-compact trigger."
    )


def test_the_line_adds_a_hint_from_80_percent() -> None:
    assert "/compact" not in meter.line_for(239_000, 300_000)
    assert "/compact" in meter.line_for(240_000, 300_000)


# --- events and bands -------------------------------------------------------


def test_every_prompt_gets_a_line(tmp_path: Path) -> None:
    path = _transcript(tmp_path, _assistant(1, 120_000, 0))
    first = meter.run(_payload(path), ENV)
    second = meter.run(_payload(path), ENV)
    assert _context(first) == _context(second)
    assert json.loads(first)["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"


def test_a_tool_call_speaks_only_on_a_new_band(tmp_path: Path) -> None:
    path = _transcript(tmp_path, _assistant(1, 120_000, 0))
    assert meter.run(_payload(path, "PostToolUse"), ENV)  # first sight: band 2
    assert meter.run(_payload(path, "PostToolUse"), ENV) == ""  # still band 2
    path = _transcript(tmp_path, _assistant(1, 149_000, 0))
    assert meter.run(_payload(path, "PostToolUse"), ENV) == ""
    path = _transcript(tmp_path, _assistant(1, 150_000, 0))
    out = meter.run(_payload(path, "PostToolUse"), ENV)
    assert json.loads(out)["hookSpecificOutput"]["hookEventName"] == "PostToolUse"


def test_a_compaction_drop_is_a_new_band_too(tmp_path: Path) -> None:
    path = _transcript(tmp_path, _assistant(1, 290_000, 0))
    assert meter.run(_payload(path, "PostToolUse"), ENV)
    path = _transcript(tmp_path, _assistant(1, 40_000, 0))
    assert "~40k" in _context(meter.run(_payload(path, "PostToolUse"), ENV))


def test_bands_are_per_session(tmp_path: Path) -> None:
    path = _transcript(tmp_path, _assistant(1, 120_000, 0))
    assert meter.run(_payload(path, "PostToolUse", "a"), ENV)
    assert meter.run(_payload(path, "PostToolUse", "b"), ENV)


def test_a_hostile_session_id_stays_inside_the_state_dir(tmp_path: Path) -> None:
    path = _transcript(tmp_path, _assistant(1, 120_000, 0))
    assert meter.run(_payload(path, "PostToolUse", "../../etc/x"), ENV)
    assert meter._state_file("../../etc/x").parent == tmp_path / "t" / "claude-context-meter"


def test_a_session_id_with_no_safe_characters_gets_a_file_name() -> None:
    assert meter._state_file("///").name == "unknown"


@pytest.mark.parametrize(
    "stdin",
    [
        "not json",
        "[]",
        "{}",
        json.dumps({"hook_event_name": "UserPromptSubmit"}),
        json.dumps({"hook_event_name": "Stop", "transcript_path": "/x"}),
        json.dumps({"hook_event_name": "UserPromptSubmit", "transcript_path": "/nope"}),
    ],
)
def test_anything_unreadable_prints_nothing(stdin: str) -> None:
    assert meter.run(stdin, ENV) == ""


def test_a_subagent_tool_call_gets_no_line_and_moves_no_band(tmp_path: Path) -> None:
    path = _transcript(tmp_path, _assistant(1, 120_000, 0))
    sub = json.loads(_payload(path, "PostToolUse"))
    sub["agent_id"] = "a1b2"
    assert meter.run(json.dumps(sub), ENV) == ""
    assert not meter._state_file("s1").exists()
    # The parent's own first tool call still hears about its band.
    assert meter.run(_payload(path, "PostToolUse"), ENV) != ""


def test_main_prints_nothing_when_run_raises(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def boom(*_: object) -> str:
        raise RuntimeError("boom")

    monkeypatch.setattr(meter, "run", boom)
    monkeypatch.setattr(meter.sys, "stdin", __import__("io").StringIO("{}"))
    meter.main()
    assert capsys.readouterr().out == ""


def test_an_unwritable_state_dir_does_not_raise(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x")
    # The state dir would sit under a regular file, so mkdir fails.
    monkeypatch.setattr(meter.tempfile, "gettempdir", lambda: str(blocker))
    path = _transcript(tmp_path, _assistant(1, 120_000, 0))
    assert meter.band_changed("s1", 120_001) is True
    assert _context(meter.run(_payload(path), ENV)).startswith("context-meter: ~120k")


# --- the script end to end and its wiring -----------------------------------


def test_the_script_fails_open_with_exit_0(tmp_path: Path) -> None:
    for stdin in ("garbage", _payload(str(tmp_path / "missing"))):
        result = subprocess.run(  # noqa: S603 — a fixed repo script, test-authored input
            [sys.executable, str(_PATH)],
            input=stdin,
            capture_output=True,
            text=True,
            timeout=10,
            env={**os.environ, "TMPDIR": str(tmp_path)},
        )
        assert result.returncode == 0
        assert result.stdout == ""


def test_the_script_prints_one_json_line(tmp_path: Path) -> None:
    path = _transcript(tmp_path, _assistant(1, 120_000, 0))
    result = subprocess.run(  # noqa: S603 — a fixed repo script, test-authored input
        [sys.executable, str(_PATH)],
        input=_payload(path),
        capture_output=True,
        text=True,
        timeout=10,
        env={**os.environ, "TMPDIR": str(tmp_path), "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "30"},
    )
    assert result.returncode == 0
    assert "~120k" in _context(result.stdout)


def test_settings_wire_it_on_prompts_and_every_tool_call() -> None:
    hooks = json.loads((_ROOT / ".claude" / "settings.json").read_text())["hooks"]

    def commands(event: str) -> list[tuple[str | None, str]]:
        return [(g.get("matcher"), h["command"]) for g in hooks[event] for h in g["hooks"]]

    assert any("context_meter.py" in c for _, c in commands("UserPromptSubmit"))
    assert ("*", 'python3 "$CLAUDE_PROJECT_DIR/.claude/hooks/context_meter.py"') in commands(
        "PostToolUse"
    )
