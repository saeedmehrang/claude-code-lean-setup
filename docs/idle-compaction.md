# Compacting before the prompt cache goes cold

## Why it matters

Claude Code caches the conversation prefix. A Claude subscription's main
conversation, within the plan's included usage, gets a **1-hour** cache;
subagents get 5 minutes, and in overage the main conversation drops to 5
minutes too.

A message sent after the cache expires pays to write the whole context back
into the cache. By Anthropic's cache multipliers a 1-hour cache write costs 2x
base input and a cache read 0.1x, so resuming a 300k-token session cold costs
roughly 600k token-equivalents. Compacting it while warm costs one cached read
of the 300k, the summary's output and a new prefix of 20–40k: roughly **8–10x
cheaper**. The price is that a summary is lossy, which the Compact
Instructions in CLAUDE.md and the post-compact hook exist to limit.

## What this blueprint sets

| Setting | Value | Effect |
|---|---|---|
| `idleCompaction` | `true` (the default) | Built-in idle compaction on |
| `autoCompactEnabled` | `true` (the default) | Idle compaction needs it |
| `CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS` | `100000` | Idle-compact a session from 100k tokens (default 200k, floor 100k) |
| `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` | `30` | Auto-compact at 30% of the window (~300k on a 1M model) |
| `statusLine.refreshInterval` | `60` | The status line re-runs while idle, so its cache clock moves |

## How idle compaction behaves (observed)

- About 55 minutes after the last request, while the cache is still warm,
  Claude Code writes the summary in the background and holds it.
- It is applied when the next message arrives, with the notice "Compacted
  using a summary written while you were away". That first message then pays
  for the small post-summary prefix, not the old context.
- The env value is read when the Claude Code process starts: a session
  started before the setting was added never idle-compacts under 200k.

## When it does not fire

1. **The process is not running.** A closed panel or a session that was never
   reopened has nothing to run the timer.
2. **The machine sleeps**, or the container VM pauses. On a Mac host, run
   `host/keep-awake.sh` (`caffeinate -ims` in the background).
3. **The 5-minute TTL** (overage, or subagents): idle compaction does not
   apply at all.

In those cases the status line reads `cache cold: /compact <focus> before the
next task`. Make the next message a `/compact <focus>`: it still pays one cold
read, but every turn after it runs on the small context.

## Seeing it from inside a session

The status line shows context to the user, not to the model. The
`context_meter.py` hook adds a line like

    context-meter: ~105k tokens in context, 35% of the ~300k auto-compact trigger.

to the model's context on every prompt, and on a tool call when the figure
crosses a new 50k band, so a long autonomous turn can checkpoint before an
auto-compaction lands. It assumes a 1M window; set `CONTEXT_METER_WINDOW` for
a smaller model.
