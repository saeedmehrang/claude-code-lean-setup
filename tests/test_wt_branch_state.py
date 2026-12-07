"""`tools/wt.sh`'s merge detection (`branch_state`), exercised black-box.

`prune` deletes only what `branch_state` calls `merged`, so a wrong answer
either way is expensive: a false `merged` destroys work, and a false "not
merged" lets merged worktrees and branch refs pile up forever.

The content test alone (replay the branch's tree onto its merge-base and ask
`git cherry` whether that patch is upstream) misses a branch landed with a
merge commit or fast-forwarded: the merge-base IS the branch tip, the replayed
diff is empty, and `git cherry` reports an empty patch as NOT upstream (`+`).
So `branch_state` checks ancestry first; these tests pin both paths.

Each test builds a throwaway repo with a bare `origin`, lands branches the way
GitHub would, and reads the state column of `wt.sh list` — the same function
`prune` acts on.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

WT_SH = Path(__file__).resolve().parents[1] / "tools" / "wt.sh"
GIT = shutil.which("git") or ""
BASH = shutil.which("bash") or ""

pytestmark = pytest.mark.skipif(not (GIT and BASH), reason="needs git and bash")


def _run(argv: list[str], cwd: Path, env: dict[str, str] | None = None) -> str:
    return subprocess.run(  # noqa: S603 — absolute git/bash, our script, tmp paths
        argv, cwd=cwd, env=env, check=True, capture_output=True, text=True
    ).stdout


def _git(cwd: Path, *args: str) -> str:
    return _run([GIT, *args], cwd).strip()


def _wt(repo: Path, tmp_path: Path, *args: str) -> str:
    env = {**os.environ, "WT_ROOT": str(tmp_path / "wt-root"), "NO_COLOR": "1"}
    return _run([BASH, str(WT_SH), *args], repo, env)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A clone of a bare origin with one commit on main, pushed."""
    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    _git(tmp_path, "clone", "-q", str(origin), str(work))
    _git(work, "config", "user.email", "wt-test@example.com")
    _git(work, "config", "user.name", "wt test")
    _git(work, "config", "commit.gpgsign", "false")
    _git(work, "symbolic-ref", "HEAD", "refs/heads/main")
    (work / "README").write_text("base\n")
    _git(work, "add", "README")
    _git(work, "commit", "-q", "-m", "base")
    _git(work, "push", "-q", "-u", "origin", "main")
    return work


def _branch_with_commit(repo: Path, branch: str, *, push: bool) -> None:
    """Create `branch` off main with one commit touching its own file."""
    _git(repo, "checkout", "-q", "-b", branch, "main")
    (repo / f"{branch}.txt").write_text(f"{branch}\n")
    _git(repo, "add", f"{branch}.txt")
    _git(repo, "commit", "-q", "-m", f"work on {branch}")
    if push:
        _git(repo, "push", "-q", "-u", "origin", branch)
    _git(repo, "checkout", "-q", "main")


def _land(repo: Path, branch: str, how: str) -> None:
    """Land `branch` on origin/main the way GitHub's merge button would."""
    _git(repo, "checkout", "-q", "main")
    if how == "merge-commit":
        _git(repo, "merge", "-q", "--no-ff", branch, "-m", f"Merge {branch}")
    elif how == "fast-forward":
        _git(repo, "merge", "-q", "--ff-only", branch)
    elif how == "squash":
        _git(repo, "merge", "-q", "--squash", branch)
        _git(repo, "commit", "-q", "-m", f"{branch} (squashed)")
    else:  # pragma: no cover - test-authoring guard
        raise ValueError(how)
    _git(repo, "push", "-q", "origin", "main")


def _states(repo: Path, tmp_path: Path, *branches: str) -> dict[str, str]:
    """`wt.sh list`'s state column for each branch, via a worktree apiece."""
    for b in branches:
        _git(repo, "worktree", "add", "-q", str(tmp_path / f"wt-{b}"), b)
    _git(repo, "fetch", "-q", "--prune", "origin")
    out = _wt(repo, tmp_path, "list")
    states = {}
    for line in out.splitlines():
        cols = line.split()
        if len(cols) >= 3 and cols[2] in branches:
            states[cols[2]] = cols[1]
    assert set(states) == set(branches), out
    return states


# --- merges that keep the branch's own commits --------------------------------


@pytest.mark.parametrize("how", ["merge-commit", "fast-forward"])
def test_a_branch_landed_without_squash_reads_merged(repo, tmp_path, how):
    _branch_with_commit(repo, "feat", push=True)
    _land(repo, "feat", how)
    assert _states(repo, tmp_path, "feat") == {"feat": "merged"}


def test_merged_even_after_github_deletes_the_remote_branch(repo, tmp_path):
    _branch_with_commit(repo, "feat", push=True)
    _land(repo, "feat", "merge-commit")
    _git(repo, "push", "-q", "origin", "--delete", "feat")
    assert _states(repo, tmp_path, "feat") == {"feat": "merged"}


# --- what must keep working --------------------------------------------------


def test_a_squash_merged_branch_still_reads_merged(repo, tmp_path):
    _branch_with_commit(repo, "feat", push=True)
    _land(repo, "feat", "squash")
    assert _states(repo, tmp_path, "feat") == {"feat": "merged"}


def test_work_committed_after_a_merge_is_never_merged(repo, tmp_path):
    """The dangerous direction: merged once, then kept working unpushed.

    The branch is no longer an ancestor of origin/main, and its new commit
    exists only here — `prune` must keep it.
    """
    _branch_with_commit(repo, "feat", push=True)
    _land(repo, "feat", "merge-commit")
    _git(repo, "checkout", "-q", "feat")
    (repo / "more.txt").write_text("more\n")
    _git(repo, "add", "more.txt")
    _git(repo, "commit", "-q", "-m", "follow-up")
    _git(repo, "checkout", "-q", "main")
    assert _states(repo, tmp_path, "feat") == {"feat": "unpushed:1"}


def test_unmerged_branches_keep_their_states(repo, tmp_path):
    _branch_with_commit(repo, "pushed-only", push=True)
    _branch_with_commit(repo, "local-only", push=False)
    assert _states(repo, tmp_path, "pushed-only", "local-only") == {
        "pushed-only": "pushed",
        "local-only": "unpushed:1",
    }


def test_prune_dry_run_offers_a_merge_committed_worktree(repo, tmp_path):
    """End to end: the verb that acts on the state."""
    _branch_with_commit(repo, "feat", push=True)
    _branch_with_commit(repo, "open-pr", push=True)
    _land(repo, "feat", "merge-commit")
    _states(repo, tmp_path, "feat", "open-pr")  # creates the worktrees
    out = _wt(repo, tmp_path, "prune", "--no-fetch")
    to_remove, kept = out.split("kept")[0], out.split("kept")[-1]
    assert "feat" in to_remove and "wt-feat" in to_remove, out
    assert "open-pr" in kept, out
    # Dry run: nothing was actually removed.
    assert (tmp_path / "wt-feat").is_dir()


def test_prune_execute_deletes_a_merged_branch_that_has_no_worktree(repo, tmp_path):
    """--execute with nothing in the worktree list: the empty-list path.

    On macOS's /bin/bash 3.2, expanding an empty array under `set -u` is an
    "unbound variable" error, so this aborted before deleting anything.
    """
    _branch_with_commit(repo, "feat", push=True)
    _land(repo, "feat", "merge-commit")
    out = _wt(repo, tmp_path, "prune", "--execute", "--no-fetch")
    assert "deleted branch feat" in out, out
    assert _git(repo, "branch", "--list", "feat") == ""
