#!/usr/bin/env bash
# Health check of the mediator service. Run as root: sudo cb-mediator-health   (exit 0 = healthy, 1 = not)
# Prints states and numbers only: no key, no answer text. The key goes to curl through a root-only temp file,
# never on the command line.
set -uo pipefail
SERVICE=cb-mediator
ENV_FILE=/etc/cb-mediator/mediator.env
LOG=/var/log/cb-mediator/mediator.log
USAGE=/var/lib/cb-mediator/usage.json
bad=0

if systemctl is-active --quiet $SERVICE; then
  echo "service: active since $(systemctl show -p ActiveEnterTimestamp --value $SERVICE)"
else
  echo "service: NOT active ($(systemctl is-active $SERVICE))"; bad=1
fi
echo "restarts so far: $(systemctl show -p NRestarts --value $SERVICE)"

if [ -f "$LOG" ]; then
  echo "last start: $(grep '"mediator_start"' "$LOG" | tail -1 | cut -c1-200)"
  since="$(date -u -d '-10 min' +%Y-%m-%dT%H:%M 2>/dev/null || true)"
  errs="$(awk -v s="$since" -F'"ts":"' 'NF>1 && substr($2,1,16)>=s' "$LOG" | grep -c '"poll_error"' || true)"
  echo "poll errors in the last 10 minutes: $errs"; [ "${errs:-0}" -gt 20 ] && bad=1
  grep -q '"spend_cap_reached"' <(tail -200 "$LOG") && { echo "SPEND CAP reached: no new rooms are taken"; bad=1; }
  echo "rooms closed (last start): $(grep -c '"room_closed"' "$LOG" || true) in the whole log"
else
  echo "log file $LOG not found yet"
fi

[ -f "$USAGE" ] && echo "usage this month: $(cat "$USAGE")"

# Can this machine reach the rooms server with the mediator key? (GET /mediator/work?wait=0 answers 200)
if [ -r "$ENV_FILE" ]; then
  server="$(grep '^ROOMS_SERVER=' "$ENV_FILE" | cut -d= -f2-)"
  hdr="$(mktemp)"; chmod 600 "$hdr"
  printf 'authorization: Bearer %s\n' "$(grep '^ROOMS_MEDIATOR_KEY=' "$ENV_FILE" | cut -d= -f2-)" > "$hdr"
  code="$(curl -s -o /dev/null -w '%{http_code}' -H @"$hdr" "$server/mediator/work?wait=0" || echo 000)"
  rm -f "$hdr"
  echo "rooms server with mediator key: HTTP $code"; [ "$code" = "200" ] || bad=1
fi

[ $bad -eq 0 ] && echo "HEALTHY" || echo "NOT HEALTHY"
exit $bad
