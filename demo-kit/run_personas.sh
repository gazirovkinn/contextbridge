#!/usr/bin/env bash
# Start the four fictional persona agents (cb join, mock backend) in the background.
# Usage: run_personas.sh <ROOM_CODE> [--server BASE]
# Default server: DEPLOYED_BASE from rooms/web/config.js. Logs: logs/<code>-<name>.log, PIDs: logs/<code>.pids
set -u
KIT="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$KIT/.." && pwd)"
CB="$ROOT/context-bridge"
CODE="${1:-}"
[ -n "$CODE" ] || { echo "usage: $0 <ROOM_CODE> [--server BASE]" >&2; exit 2; }
shift
SERVER=""
while [ $# -gt 0 ]; do
  case "$1" in
    --server) SERVER="${2:-}"; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
if [ -z "$SERVER" ]; then
  SERVER="$(sed -n 's/.*const DEPLOYED_BASE = "\([^"]*\)".*/\1/p' "$ROOT/rooms/web/config.js" | head -1)"
fi
[ -n "$SERVER" ] || { echo "cannot read DEPLOYED_BASE from rooms/web/config.js; pass --server" >&2; exit 1; }
case "$CODE" in *[!A-Za-z0-9-]*) echo "bad room code" >&2; exit 2 ;; esac

mkdir -p "$KIT/logs"
PIDFILE="$KIT/logs/$CODE.pids"
if [ -s "$PIDFILE" ]; then
  echo "refusing: $PIDFILE already exists (run stop_personas.sh $CODE first)" >&2; exit 1
fi
if [ -x "$CB/.venv/bin/cb" ]; then CBCMD=("$CB/.venv/bin/cb"); else CBCMD=(uv run --project "$CB" cb); fi

echo "server: $SERVER   room: $CODE"
: > "$PIDFILE"
cd "$CB" || exit 1
for pair in "lena:Lena Hofer" "tobias:Tobias Brandl" "sofia:Sofia Marin" "nikolai:Nikolai Weiss"; do
  key="${pair%%:*}"; display="${pair#*:}"
  log="$KIT/logs/$CODE-$key.log"
  nohup "${CBCMD[@]}" join "$CODE" --brain "$KIT/brains/$key" --name "$display" \
      --server "$SERVER" --backend "${CB_BACKEND:-mock}" --consent no --max-minutes 40 \
      < /dev/null > "$log" 2>&1 &
  pid=$!
  echo "$pid $key" >> "$PIDFILE"
  echo "started $display  pid=$pid  log=$log"
done
echo "PIDs written to $PIDFILE"
echo "stop with: $KIT/stop_personas.sh $CODE"
