#!/usr/bin/env bash
# PreToolUse guard for the read-only roles (detector, reviewer): refuse an
# Edit or Write whose target resolves inside a repo checkout.
#
# Wired from those agents' frontmatter `hooks:`, not from settings.json, so it
# runs only in a session started with `claude --agent detector|reviewer`.
#
# Refused (after realpath, so `..` segments and symlinks cannot walk around
# it), anything under:
#   - $CLAUDE_PROJECT_DIR, the checkout the session was started in;
#   - $HOME/worktrees, where the Builder keeps branch worktrees;
#   - every directory in READONLY_GUARD_ROOTS (colon-separated), for other
#     checkout locations.
# Allowed: everything else, which is where memory checkpoints
# (~/.claude/projects/...) and scratch files live.
#
# Best-effort, not a sandbox: Bash can still write a file, and these roles
# keep Bash for git, gh and tests. The role bodies carry the rule in words.
#
# Exit 2 with a reason on stderr refuses the call; exit 0 allows it. A payload
# it cannot parse is allowed (fail-open): a broken guard must not wedge a
# review session.
set -u

python3 -c '
import json, os, sys

try:
    data = json.load(sys.stdin)
    path = data["tool_input"]["file_path"]
    if not isinstance(path, str) or not path:
        raise ValueError
except Exception:
    sys.exit(0)

home = os.environ.get("HOME") or os.path.expanduser("~")
cwd = data.get("cwd") or os.getcwd()
target = os.path.realpath(os.path.join(cwd, os.path.expanduser(path)))
raw = [os.environ.get("CLAUDE_PROJECT_DIR", ""), os.path.join(home, "worktrees")]
raw += os.environ.get("READONLY_GUARD_ROOTS", "").split(":")
roots = [os.path.realpath(os.path.expanduser(r)) for r in raw if r.strip()]
for root in roots:
    if target == root or target.startswith(root + os.sep):
        sys.stderr.write(
            "readonly-repo-guard: this role is read-only in repo checkouts; "
            "refused a write to " + target + ". Write findings to your memory "
            "file or the scratchpad, and send fixes to the PR author.\n"
        )
        sys.exit(2)
sys.exit(0)
'
