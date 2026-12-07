#!/usr/bin/env bash
# Keep a macOS host awake so Claude Code's idle compaction can run.
#
# Idle compaction summarises a large idle session shortly before its 1-hour
# prompt cache expires. It needs the Claude Code process running (the VS Code
# panel or terminal open) and the machine awake. A sleeping Mac, or a paused
# container VM, means it never fires, and the next message re-caches the whole
# context cold.
#
#   host/keep-awake.sh          start caffeinate in the background (display may sleep)
#   host/keep-awake.sh --stop   stop it
#   host/keep-awake.sh --status show whether it runs
#
# caffeinate flags: -i no idle sleep, -m no disk sleep, -s no system sleep on
# AC power. Add -d to keep the display on too; without -d the screen still
# dims and sleeps. Closing the lid still sleeps a laptop unless it is on AC
# power with an external display.
set -u

if [ "$(uname)" != Darwin ]; then
  echo "keep-awake: caffeinate is macOS-only; on Linux use systemd-inhibit." >&2
  exit 1
fi

case "${1:-}" in
  --stop)
    pkill -x caffeinate && echo "keep-awake: stopped" || echo "keep-awake: not running"
    ;;
  --status)
    pgrep -x caffeinate >/dev/null && echo "keep-awake: running (pid $(pgrep -x caffeinate | tr '\n' ' '))" \
      || echo "keep-awake: not running"
    ;;
  "")
    if pgrep -x caffeinate >/dev/null; then
      echo "keep-awake: already running"
    else
      nohup caffeinate -ims >/dev/null 2>&1 &
      echo "keep-awake: started (pid $!); stop with $0 --stop"
    fi
    ;;
  *)
    echo "usage: $0 [--stop|--status]" >&2
    exit 2
    ;;
esac
