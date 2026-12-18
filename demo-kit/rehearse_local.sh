#!/usr/bin/env bash
# Local rehearsal: dev server + mock mediator (from a COPY of rooms/, so rooms/ is never written),
# a room created over HTTP, the four personas joined with run_personas.sh, host presses start.
# Stops everything it started, by PID. Writes logs/rehearsal-*.log. Needs deno and uv.
set -u
KIT="$(cd "$(dirname "$0")" && pwd)"; ROOT="$(cd "$KIT/.." && pwd)"
LOGS="$KIT/logs"; mkdir -p "$LOGS"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/cb-rehearsal.XXXXXX")"
free_port() { python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1])'; }
PORT="$(free_port)"; BASE="http://127.0.0.1:$PORT"
SRVPID=""; MEDPID=""; CODE=""
cleanup() {
  [ -n "$CODE" ] && [ -s "$LOGS/$CODE.pids" ] && "$KIT/stop_personas.sh" "$CODE"
  [ -n "$MEDPID" ] && kill "$MEDPID" 2>/dev/null && echo "stopped mediator pid=$MEDPID"
  [ -n "$SRVPID" ] && kill "$SRVPID" 2>/dev/null && echo "stopped dev server pid=$SRVPID"
  rm -rf "$WORK"
}
trap cleanup EXIT
if [ "${1:-}" = "--patched-client" ]; then
  # The v5 server adds fields (my_view_url, stance, auto_act, ...) that the unmodified runner rejects (client.py _closed).
  # Proof-only workaround: run the runners from a COPY of the package with those names allowed. context-bridge/ is not edited.
  rsync -a --exclude .venv --exclude brains --exclude runs "$ROOT/context-bridge/contextbridge/" "$WORK/cbpatch/contextbridge/"
  sed -i '' -e 's/^    if extra:$/    if False and extra:/' "$WORK/cbpatch/contextbridge/rooms/client.py"   # _closed(): tolerate new server fields
  export PYTHONPATH="$WORK/cbpatch"; echo "using PATCHED runner copy (proof only)"
fi
rsync -a --exclude .dev --exclude .env --exclude .mediator_key --exclude runs.jsonl "$ROOT/rooms/" "$WORK/rooms/"
cd "$WORK/rooms" || exit 1
export ROOMS_MEDIATOR_KEY="$(python3 -c 'import secrets;print(secrets.token_urlsafe(32))')"   # never printed
export DENO_NO_UPDATE_CHECK=1 NO_COLOR=1
deno task dev -- --port "$PORT" > "$LOGS/rehearsal-server.log" 2>&1 & SRVPID=$!
for i in $(seq 1 40); do curl -s -o /dev/null "$BASE/web/" && break; sleep 0.5; done
deno task mediator -- --server "$BASE" --backend mock --round-wait 25 --seal-wait 15 > "$LOGS/rehearsal-mediator.log" 2>&1 & MEDPID=$!
echo "server pid=$SRVPID port=$PORT; mediator pid=$MEDPID (copy of rooms in $WORK)"
RESP="$(curl -s -X POST "$BASE/rooms" -H 'content-type: application/json' -d '{"title":"Hackathon day plan (rehearsal)","goal":"What should our team build in one day at this hackathon?","template":"open","max_participants":6,"stance":"honest","host_name":"Host Demo"}')"
case "$RESP" in *'"host_seat"'*) ;; *) echo "room create failed: $(printf '%s' "$RESP" | cut -c1-300)"; exit 1;; esac
CODE="$(printf '%s' "$RESP" | python3 -c 'import json,sys;print(json.load(sys.stdin)["code"])')"
HOST="$(printf '%s' "$RESP" | python3 -c 'import json,sys;print(json.load(sys.stdin)["host_seat"])')"
echo "room code: $CODE"
"$KIT/run_personas.sh" "$CODE" --server "$BASE"
for i in $(seq 1 60); do
  S="$(curl -s "$BASE/rooms/$CODE")"
  [ "$(printf '%s' "$S" | python3 -c 'import json,sys;print(json.load(sys.stdin).get("mediator_ready"))')" = "True" ] && break; sleep 1
done
sleep 8   # let the four runners finish joining
curl -s -X POST "$BASE/rooms/$CODE/start" -H "authorization: Bearer $HOST" -o "$LOGS/rehearsal-start.json" -w "start http %{http_code}\n"
for i in $(seq 1 90); do
  alive=0; while read -r pid n; do kill -0 "$pid" 2>/dev/null && alive=$((alive+1)); done < "$LOGS/$CODE.pids"
  [ "$alive" -eq 0 ] && break; sleep 2
done
echo "runners still alive: $alive"
for k in lena tobias sofia nikolai; do echo "--- $k"; grep -E "^(== |A[0-9]+:|Q[0-9]+:|task card|labels)" "$LOGS/$CODE-$k.log" | cut -c1-160 | head -14; done
