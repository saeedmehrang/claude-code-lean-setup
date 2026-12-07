#!/usr/bin/env bash
# SessionStart hook, matcher "compact": runs right after a compaction, and
# whatever it prints is added to the model's context. It restates the live
# facts a summary is most likely to blur (branch, recent commits, dirty
# files), gives the path of the full pre-compaction transcript, and points
# back at the durable notes.
#
# It must never fail a session: no `set -e`, every git call is guarded, and
# the script always exits 0.
#
# Set POST_COMPACT_SKIP_GIT=1 where git must not run.

input=$(cat)
cwd=$(printf '%s' "$input" | python3 -c \
  'import json,sys; print(json.load(sys.stdin).get("cwd",""))' 2>/dev/null)
[ -n "$cwd" ] && [ -d "$cwd" ] || cwd=${CLAUDE_PROJECT_DIR:-$PWD}
transcript=$(printf '%s' "$input" | python3 -c \
  'import json,sys; print(json.load(sys.stdin).get("transcript_path",""))' 2>/dev/null)

echo "Context was just compacted. The summary above is lossy."
if [ -n "$transcript" ]; then
  echo "The full pre-compaction transcript is $transcript: grep it (never read"
  echo "it whole) for an exact id, sha, figure or user quote the summary blurred."
fi

# --no-optional-locks keeps `git status` read-only: without it, status takes
# index.lock to refresh the index and can fail a commit running in another
# session on the same checkout.
g() { git --no-optional-locks -C "$cwd" "$@"; }

if [ "${POST_COMPACT_SKIP_GIT:-}" = 1 ]; then
  echo "(git state skipped: POST_COMPACT_SKIP_GIT=1.)"
elif ! g rev-parse --git-dir >/dev/null 2>&1; then
  echo "(No git state: $cwd is not a git checkout, or git failed there.)"
else
  echo
  echo "Live git state (read now, not from the summary):"
  echo "- cwd: $cwd"
  # --show-current prints nothing (and exits 0) on a detached HEAD.
  branch=$(g branch --show-current 2>/dev/null)
  echo "- branch: ${branch:-(detached HEAD or unknown)}"
  echo "- last commits:"
  g log -3 --format='    %h %s' 2>/dev/null
  dirty=$(g status --porcelain 2>/dev/null)
  if [ -n "$dirty" ]; then
    echo "- uncommitted files ($(printf '%s\n' "$dirty" | wc -l | tr -d ' ')):"
    printf '%s\n' "$dirty" | head -15 | sed 's/^/    /'
  else
    echo "- working tree clean"
  fi
fi

cat <<'EOT'

Before continuing:
1. Re-read the memory file for the task in progress (the last "RESUME HERE"
   block); it is fresher than the summary.
2. Treat ids, hashes, PR numbers and run ids in the summary as unverified
   until checked against git, gh or the file they came from.
3. An approval or "ask first" answer given this session counts only if the
   summary quotes the user's words; if it is paraphrased or missing, ask again.
EOT
exit 0
