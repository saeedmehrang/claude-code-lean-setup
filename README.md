# Claude Code session blueprint

A drop-in `.claude/` setup for running Claude Code on a repo with several
sessions in parallel, while keeping each session's context, and its token
bill, small.

## What it gives you

| Piece | File | Does |
|---|---|---|
| Compaction settings | `.claude/settings.json` | Auto-compact at 30%; idle-compact from 100k tokens; subagents cannot spawn subagents |
| Status line with cache clock | `.claude/statusline.py` | Model, context %, a `/compact` hint from 20%, and minutes left on the prompt cache; says "cache cold" when it expired on a large context |
| Context meter | `.claude/hooks/context_meter.py` | Tells the *model* how full its context is, on every prompt and on each 50k growth |
| Post-compact hook | `.claude/hooks/post-compact-context.sh` | After a compaction: transcript path, live git state, "re-check ids and approvals" |
| Roles | `.claude/agents/{conductor,builder,detector,reviewer}.md` | Parallel-session roles, run with `claude --agent <role>` |
| Workers | `.claude/agents/{sonnet-high,opus-medium}.md` | Subagents a Builder hands scoped files to |
| Read-only guard | `.claude/hooks/readonly-repo-guard.sh` | Refuses Edit/Write into checkouts for the detector and reviewer |
| Lean CLAUDE.md | `templates/CLAUDE.md`, `.claude/rules/example.md` | A short always-loaded briefing; detail in path-scoped rule files |
| Worktrees | `tools/wt.sh` | One checkout per branch under `~/worktrees/`: `new`, `save`, `finish`, `list` (merged/pushed/unpushed, squash merges included), `drop`, `prune` (dry run unless `--execute`) |
| Host keep-awake | `host/keep-awake.sh` | `caffeinate` on a Mac host, so idle compaction can run |
| Tests | `tests/` | pytest for every script above, and a 16 KB cap on CLAUDE.md |

Background: [docs/idle-compaction.md](docs/idle-compaction.md) (why and when
compaction pays) and [docs/roles.md](docs/roles.md) (the review flow).

## Install

```bash
./install.sh /path/to/your/project
```

It copies `.claude/`, the tests (to `tests/claude_setup/`) and the CLAUDE.md
template, and **skips any file that already exists** — merge those by hand,
`settings.json` especially. Then:

1. Rewrite `CLAUDE.md` for your project; keep it under 16 KB. Move area detail
   into `.claude/rules/<area>.md` with `paths:` globs, and list each rule file
   in the "Before you…, read" table (rule files never load from Bash alone).
2. If your checkouts live elsewhere than the project dir and
   `$HOME/worktrees/`, set `READONLY_GUARD_ROOTS` (colon-separated) for the
   guard.
3. On a model with a window other than 1M tokens, set `CONTEXT_METER_WINDOW`.
4. Restart Claude Code sessions: env values are read at process start.

## On the host (macOS)

Idle compaction needs the Claude Code process running and the machine awake.

```bash
host/keep-awake.sh            # caffeinate -ims in the background; screen may still sleep
host/keep-awake.sh --status
host/keep-awake.sh --stop
```

Use `caffeinate -dims` instead if the display must stay on too. In a
container VM on a Mac, the VM sleeps with the host, so
the same command covers it. Leave the VS Code panel or terminal of each large
session open.

## Run the tests

```bash
python3 -m pytest tests -q
```

Python 3.11+ and pytest; everything else is stdlib.

## Requirements and limits

- Claude Code with `--agent`, agent `hooks:`/`omitClaudeMd` frontmatter, and
  `statusLine.refreshInterval`.
- The 1-hour cache, and so idle compaction, applies to a subscription's main
  conversation within its included usage; in overage it is 5 minutes and idle
  compaction does not apply.
- The read-only guard is best-effort: Bash can still write.
