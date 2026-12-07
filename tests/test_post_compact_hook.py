""".claude/hooks/post-compact-context.sh: what a session sees after compaction."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / ".claude" / "hooks" / "post-compact-context.sh"
BASH = shutil.which("bash") or "/bin/bash"
GIT = shutil.which("git") or "git"


def _run(payload: str, **env: str) -> subprocess.CompletedProcess[str]:
    full = dict(os.environ)
    full.update(env)
    return subprocess.run(  # noqa: S603 — a fixed repo script, test-authored input
        [BASH, str(HOOK)], input=payload, capture_output=True, text=True, timeout=20, env=full
    )


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (
        ["init", "-q", "-b", "work"],
        ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "--allow-empty", "-m", "first commit"],
    ):
        subprocess.run([GIT, "-C", str(repo), *args], check=True, capture_output=True)  # noqa: S603
    return repo


def test_it_prints_the_transcript_and_live_git_state(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "dirty.txt").write_text("x")
    out = _run(json.dumps({"cwd": str(repo), "transcript_path": "/t/s.jsonl"}))
    assert out.returncode == 0
    assert "/t/s.jsonl" in out.stdout
    assert "- branch: work" in out.stdout
    assert "first commit" in out.stdout
    assert "dirty.txt" in out.stdout


def test_skip_git_prints_no_git_state(tmp_path: Path) -> None:
    out = _run(json.dumps({"cwd": str(_repo(tmp_path))}), POST_COMPACT_SKIP_GIT="1")
    assert out.returncode == 0
    assert "Live git state" not in out.stdout
    assert "skipped" in out.stdout


def test_a_non_repo_or_bad_payload_still_exits_0(tmp_path: Path) -> None:
    for payload in (json.dumps({"cwd": str(tmp_path)}), "not json", ""):
        out = _run(payload)
        assert out.returncode == 0
        assert "Before continuing" in out.stdout
