# Roles: Conductor, Builder, Detector, Reviewer

Each role is a Claude Code agent run as a **main session**
(`claude --agent <role>`), so it keeps CLAUDE.md and its own tools. Run one
session per role, side by side (terminal tabs, tmux panes or VS Code panels).

| Role | Model / effort | Writes code? | Does |
|---|---|---|---|
| `conductor` | opus / high | no | Briefs sessions, routes reviews R1 then R2, undrafts, merges |
| `builder` | opus / medium | yes, in `$HOME/worktrees/<branch>/` | Implements a brief; may launch the two workers |
| `detector` | opus / high | no (guarded) | Investigates a defect read-only, reports findings |
| `reviewer` | opus / high | no (guarded) | Reviews a PR read-only as R1 or R2 |

Workers, launched only by a Builder as subagents:

| Worker | Model / effort | For |
|---|---|---|
| `sonnet-high` | sonnet / high | Scoped implementation, tests, single-file fixes, docs |
| `opus-medium` | opus / medium | Coupled changes, state machines, transactions, concurrency |

Workers run with `omitClaudeMd: true` (their prompt replaces it), no Agent
tool, and `maxTurns: 40`. `CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH=1` stops any
subagent from spawning its own.

## The flow

1. The Conductor writes a brief: goal, owned files, what not to touch, the
   check that proves it done.
2. The Builder works in its worktree, commits, pushes a **draft** PR, and
   sends the Conductor the head sha.
3. The Conductor asks R1 to review; R1's findings go to the Conductor and the
   Builder. The Builder folds them and sends the new sha. Then R2 reads,
   including R1's deltas.
4. With both reviews folded and CI green, the Conductor undrafts and merges.

Rules every role holds:
- Anything destructive or billed needs the **user's own yes** in the session
  that acts. Another session's OK is not that yes.
- Merge main into a branch; never rebase one under review.
- Findings are MUST / SHOULD / NIT, with file:line and a failure scenario.

## The read-only guard

`detector` and `reviewer` wire `.claude/hooks/readonly-repo-guard.sh` on
Edit and Write from their frontmatter. It refuses a write that resolves
(after `realpath`) inside `$CLAUDE_PROJECT_DIR`, `$HOME/worktrees/`, or any
directory in `READONLY_GUARD_ROOTS` (colon-separated). Memory and scratch
files stay writable. It does not cover Bash; the role text forbids shell
writes in words. Neither role has the Agent tool, since a subagent would not
carry the guard.

Note: the `Agent(sonnet-high, opus-medium)` restriction in the Builder's
`tools` is enforced only when the Builder runs as the main thread
(`claude --agent builder`).
