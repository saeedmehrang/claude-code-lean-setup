# <Project> — Briefing

This file is loaded into every session and every turn, so it stays short
(the test in `tests/test_claude_md_budget.py` caps it at 16 KB). It holds the
rules a session must keep in mind at all times; the detail lives in
`.claude/rules/*.md` (loaded when a matching file is read or edited) and in
`docs/`.

## Before you…, read

Rule files load on Read/Write/Edit only, never on Bash, so work done through
the shell must open its rule file by hand.

| Before you… | Read |
|---|---|
| change code under `src/` | `.claude/rules/example.md` |

## Hazards (one line each, detail behind the pointer)

- Never read or source `.env`.
- <one line per rule whose breach is costly, with a pointer to the detail>

## Working in parallel sessions

- Roles: `claude --agent conductor|builder|detector|reviewer`. The Conductor
  briefs, routes reviews (R1, then R2), undrafts and merges; Builders work
  in `$HOME/worktrees/<branch>/`; Detectors and Reviewers are read-only.
- Anything destructive or billed needs the user's own yes in the session
  that acts. Another session's OK is not that yes.
- Merge main into a branch; never rebase a branch under review.

## Compact Instructions

Auto-compaction fires at 30% of the context window
(`CLAUDE_AUTOCOMPACT_PCT_OVERRIDE`). When summarising a session, keep
verbatim:

- the branch, worktree path, and every PR number, run id and commit sha in
  play, with its state;
- every user decision and approval given this session, in the user's own
  words: a paraphrased approval is not an approval;
- the next concrete step, and which memory file holds the checkpoint.

Drop tool output a re-read can recover: file dumps, test logs, diffs.

**Compact before the prompt cache goes cold.** Idle compaction compacts a
session over 100k tokens (`CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS`) shortly
before its 1-hour cache expires, but only if the machine stays awake, and
never on the 5-minute TTL. Before leaving a large session on a machine that
may sleep, run `/compact <focus>` yourself. "cache cold" on the status line
means the next message should be that `/compact`.
