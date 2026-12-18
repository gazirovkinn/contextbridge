#!/usr/bin/env bash
# Stop only the PIDs listed in logs/<code>.pids (never pattern-based).
# Usage: stop_personas.sh <ROOM_CODE>
set -u
KIT="$(cd "$(dirname "$0")" && pwd)"
CODE="${1:-}"
[ -n "$CODE" ] || { echo "usage: $0 <ROOM_CODE>" >&2; exit 2; }
case "$CODE" in *[!A-Za-z0-9-]*) echo "bad room code" >&2; exit 2 ;; esac
PIDFILE="$KIT/logs/$CODE.pids"
[ -s "$PIDFILE" ] || { echo "no pid file: $PIDFILE" >&2; exit 1; }
while read -r pid name; do
  case "$pid" in ''|*[!0-9]*) continue ;; esac
  if kill -0 "$pid" 2>/dev/null; then
    kill "$pid" 2>/dev/null && echo "stopped $name pid=$pid"
  else
    echo "already gone $name pid=$pid"
  fi
done < "$PIDFILE"
mv "$PIDFILE" "$PIDFILE.stopped"
