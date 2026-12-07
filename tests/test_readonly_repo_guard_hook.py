"""The PreToolUse hook that keeps the detector and reviewer roles read-only.

Runs .claude/hooks/readonly-repo-guard.sh on sample Edit/Write payloads: exit 2
refuses a write that resolves inside $CLAUDE_PROJECT_DIR, $HOME/worktrees/ or a
READONLY_GUARD_ROOTS entry; exit 0 allows anything else. HOME and the project
dir point at temp dirs this file builds.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / ".claude" / "hooks" / "readonly-repo-guard.sh"

BASH = shutil.which("bash") or "/bin/bash"


def _run(stdin: str, home: Path, extra: str = "") -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["HOME"] = str(home)
    env["CLAUDE_PROJECT_DIR"] = str(home.parent / "project")
    env["READONLY_GUARD_ROOTS"] = extra
    return subprocess.run(  # noqa: S603 — a fixed repo script, test-authored input
        [BASH, str(HOOK)],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=10,
        env=env,
        # Not the repo: a relative path must resolve against the payload's
        # cwd, never against wherever pytest happens to run.
        cwd=home.parent,
    )


def _payload(path: str, tool: str = "Edit", cwd: str | None = None) -> str:
    data: dict[str, object] = {"tool_name": tool, "tool_input": {"file_path": path}}
    if cwd is not None:
        data["cwd"] = cwd
    return json.dumps(data)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    (home / "worktrees" / "feature-x" / "src").mkdir(parents=True)
    (home / ".claude" / "projects" / "p" / "memory").mkdir(parents=True)
    (home.parent / "project" / "src").mkdir(parents=True)
    return home


@pytest.mark.parametrize("tool", ["Edit", "Write"])
def test_a_write_into_the_main_checkout_is_refused(home: Path, tool: str) -> None:
    result = _run(_payload(str(home.parent / "project" / "src" / "main.py"), tool), home)
    assert result.returncode == 2
    assert "read-only" in result.stderr


def test_a_write_into_a_worktree_is_refused(home: Path) -> None:
    target = home / "worktrees" / "feature-x" / "src" / "x.py"
    result = _run(_payload(str(target)), home)
    assert result.returncode == 2


def test_the_worktrees_root_itself_is_refused(home: Path) -> None:
    assert _run(_payload(str(home / "worktrees")), home).returncode == 2


def test_dotdot_cannot_walk_out_of_an_allowed_dir_into_a_worktree(home: Path) -> None:
    sneaky = home / ".claude" / ".." / "worktrees" / "feature-x" / "a.py"
    assert _run(_payload(str(sneaky)), home).returncode == 2


def test_a_symlink_into_a_worktree_is_resolved_and_refused(home: Path, tmp_path: Path) -> None:
    link = tmp_path / "innocent"
    link.symlink_to(home / "worktrees" / "feature-x")
    assert _run(_payload(str(link / "src" / "x.py")), home).returncode == 2


def test_a_relative_path_resolves_against_the_payload_cwd(home: Path) -> None:
    cwd = str(home / "worktrees" / "feature-x")
    assert _run(_payload("src/x.py", cwd=cwd), home).returncode == 2


def test_a_tilde_path_expands_to_home(home: Path) -> None:
    assert _run(_payload("~/worktrees/feature-x/a.py"), home).returncode == 2


@pytest.mark.parametrize(
    "rel",
    [
        ".claude/projects/p/memory/reviewer-notes.md",
        "notes.md",
        "worktrees-old/a.py",
    ],
)
def test_writes_outside_the_checkouts_are_allowed(home: Path, rel: str) -> None:
    result = _run(_payload(str(home / rel)), home)
    assert result.returncode == 0, result.stderr


def test_a_scratchpad_write_is_allowed(home: Path, tmp_path: Path) -> None:
    assert _run(_payload(str(tmp_path / "scratchpad" / "f.md"), "Write"), home).returncode == 0


def test_a_sibling_with_the_project_prefix_is_allowed(home: Path) -> None:
    assert _run(_payload(str(home.parent / "projectX" / "a.py")), home).returncode == 0


def test_an_extra_root_is_refused(home: Path, tmp_path: Path) -> None:
    other = tmp_path / "other-checkout"
    other.mkdir()
    assert _run(_payload(str(other / "a.py")), home).returncode == 0
    assert _run(_payload(str(other / "a.py")), home, f"{other}:").returncode == 2


def test_a_root_of_slash_does_not_refuse_everything(home: Path) -> None:
    result = _run(_payload(str(home / "notes.md")), home, "/")
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "stdin",
    [
        "not json",
        "{}",
        json.dumps({"tool_input": {}}),
        json.dumps({"tool_input": {"file_path": ""}}),
        json.dumps({"tool_input": {"file_path": 7}}),
    ],
)
def test_a_payload_it_cannot_read_is_allowed(home: Path, stdin: str) -> None:
    assert _run(stdin, home).returncode == 0


AGENTS = HOOK.parent.parent / "agents"


@pytest.mark.parametrize("role", ["detector", "reviewer"])
def test_the_role_wires_the_guard_to_edit_and_write_only(role: str) -> None:
    """Read, Bash, Glob, Grep never reach the guard: only Edit and Write do.

    So a reviewer can still read the repo, `git worktree add` into its
    scratchpad (which writes .git/worktrees inside the checkout), run targeted
    pytest (which writes __pycache__ and .pytest_cache) and use gh.
    """
    text = (AGENTS / f"{role}.md").read_text()
    front = text.split("---")[1]
    matchers = [ln.split(":", 1)[1].strip() for ln in front.splitlines() if "matcher:" in ln]
    assert matchers == ['"Edit|Write"']
    assert "readonly-repo-guard.sh" in front
    assert "Bash" not in front.split("disallowedTools:")[1].splitlines()[0]


@pytest.mark.parametrize(
    "payload",
    [
        {"tool_name": "Bash", "tool_input": {"command": "git worktree add /tmp/x HEAD"}},
        {"tool_name": "Bash", "tool_input": {"command": "pytest tests/t.py"}},
    ],
)
def test_a_bash_payload_is_allowed_if_misrouted(home: Path, payload: dict[str, object]) -> None:
    assert _run(json.dumps(payload), home).returncode == 0


def _front(name: str) -> dict[str, str]:
    front = (AGENTS / f"{name}.md").read_text().split("---")[1]
    return {
        k.strip(): v.strip()
        for k, v in (ln.split(":", 1) for ln in front.splitlines() if ln and not ln.startswith(" "))
    }


@pytest.mark.parametrize("role", ["detector", "reviewer"])
def test_a_read_only_role_cannot_start_a_subagent(role: str) -> None:
    """A subagent would not carry the role's frontmatter guard."""
    disallowed = [t.strip() for t in _front(role)["disallowedTools"].split(",")]
    assert "Agent" in disallowed
    assert "Bash" not in disallowed


@pytest.mark.parametrize("worker", ["sonnet-high", "opus-medium"])
def test_a_worker_has_only_file_and_shell_tools(worker: str) -> None:
    front = _front(worker)
    assert front["tools"] == "Read, Write, Edit, Bash, Glob, Grep"
    assert front["disallowedTools"] == "Agent"


def test_the_builder_can_launch_only_the_two_workers_and_manage_runs() -> None:
    tools = _front("builder")["tools"]
    assert tools.startswith("Agent(sonnet-high, opus-medium), ")
    for needed in ("TaskStop", "Monitor", "ListAgents", "SendMessage", "AskUserQuestion"):
        assert needed in tools.split(", ")


@pytest.mark.parametrize("name", ["builder", "sonnet-high", "opus-medium"])
def test_workers_are_told_to_use_absolute_worktree_paths(name: str) -> None:
    text = (AGENTS / f"{name}.md").read_text()
    assert "$HOME/worktrees/<branch>/" in text
