#!/usr/bin/env bash
# Install or update the ContextBridge mediator as a systemd service on a small Debian/Ubuntu VM.
# READ THIS FILE BEFORE YOU RUN IT. Run it as root from a checkout of the repository:
#
#   sudo bash rooms/ops/install.sh            first install, and every update (it is safe to run again)
#
# What it does, in order:
#   1. installs Deno at the fixed version below (checksum checked) into /usr/local/bin/deno
#   2. creates the system user cbmediator (no login shell, no home folder)
#   3. copies rooms/ (code only) to /opt/cb-mediator/rooms, owned by root, read-only for the service
#   4. creates /var/lib/cb-mediator (usage totals, run log) and /var/log/cb-mediator, owned by cbmediator, mode 700
#   5. writes /etc/cb-mediator/mediator.env (mode 600, root) - asks for the two keys without showing them - only if
#      the file does not exist yet; an existing file is never overwritten
#   6. installs the systemd unit, the logrotate rule and the health check, then enables and (re)starts the service
#      unless the env file still holds a placeholder
# It never prints a key, never puts a key on a command line, and sends nothing anywhere except the Deno download.
set -euo pipefail

DENO_VERSION="v2.9.9"   # pinned; latest 2.x on 20.12.2026 (github.com/denoland/deno/releases). Change on purpose only.
SERVICE=cb-mediator
CODE_DIR=/opt/cb-mediator
ENV_DIR=/etc/cb-mediator
ENV_FILE=$ENV_DIR/mediator.env
STATE_DIR=/var/lib/cb-mediator
LOG_DIR=/var/log/cb-mediator
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOMS_SRC="$(cd "$HERE/.." && pwd)"

[ "$(id -u)" -eq 0 ] || { echo "Run as root: sudo bash $0" >&2; exit 1; }
[ -f "$ROOMS_SRC/mediator/main.ts" ] || { echo "Run from a checkout: $ROOMS_SRC/mediator/main.ts not found" >&2; exit 1; }
umask 077

echo "== 1. Deno $DENO_VERSION"
case "$(uname -m)" in
  x86_64) TARGET=x86_64-unknown-linux-gnu ;;
  aarch64|arm64) TARGET=aarch64-unknown-linux-gnu ;;
  *) echo "Unsupported CPU $(uname -m)" >&2; exit 1 ;;
esac
if [ "$(/usr/local/bin/deno --version 2>/dev/null | head -1 | awk '{print "v"$2}')" != "$DENO_VERSION" ]; then
  command -v unzip >/dev/null && command -v curl >/dev/null || { apt-get update -qq && apt-get install -y -qq unzip curl; }
  TMP="$(mktemp -d)"
  URL="https://github.com/denoland/deno/releases/download/$DENO_VERSION/deno-$TARGET.zip"
  curl -fsSL -o "$TMP/deno.zip" "$URL"
  if curl -fsSL -o "$TMP/deno.zip.sha256sum" "$URL.sha256sum"; then
    WANT="$(awk '{print $1}' "$TMP/deno.zip.sha256sum")"
    GOT="$(sha256sum "$TMP/deno.zip" | awk '{print $1}')"
    [ "$WANT" = "$GOT" ] || { echo "Deno checksum mismatch: stop." >&2; rm -rf "$TMP"; exit 1; }
    echo "checksum ok"
  else
    echo "No checksum file published for $DENO_VERSION/$TARGET. Set DENO_SKIP_CHECKSUM=1 to install anyway." >&2
    [ "${DENO_SKIP_CHECKSUM:-0}" = "1" ] || { rm -rf "$TMP"; exit 1; }
  fi
  unzip -o -q "$TMP/deno.zip" -d "$TMP"
  install -m 755 -o root -g root "$TMP/deno" /usr/local/bin/deno
  rm -rf "$TMP"
fi
/usr/local/bin/deno --version | head -1

echo "== 2. user cbmediator"
id cbmediator >/dev/null 2>&1 || useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin cbmediator

echo "== 3. code in $CODE_DIR/rooms"
install -d -m 755 -o root -g root "$CODE_DIR"
NEW="$CODE_DIR/rooms.new"
rm -rf "$NEW"
install -d -m 755 "$NEW"
# Code and fixtures only; never a key file, a run log or a dev folder.
tar -C "$ROOMS_SRC" --exclude='./.dev' --exclude='./.mediator_key' --exclude='*.key' --exclude='./runs.jsonl' \
    --exclude='./*.env' --exclude='./node_modules' -cf - . | tar -C "$NEW" -xf -
chown -R root:root "$NEW"
chmod -R u=rwX,go=rX "$NEW"
[ -d "$CODE_DIR/rooms" ] && rm -rf "$CODE_DIR/rooms.old" && mv "$CODE_DIR/rooms" "$CODE_DIR/rooms.old"
mv "$NEW" "$CODE_DIR/rooms"

echo "== 4. state and log folders"
install -d -m 700 -o cbmediator -g cbmediator "$STATE_DIR" "$STATE_DIR/deno-cache" "$LOG_DIR"

echo "== 5. $ENV_FILE"
install -d -m 700 -o root -g root "$ENV_DIR"
if [ ! -f "$ENV_FILE" ]; then
  read -r -p "Rooms server BASE URL (the BASE line of rooms/deploy/DEPLOY.md): " BASE
  HOST="$(printf '%s' "$BASE" | sed -E 's#^https?://([^/]+).*#\1#')"
  read -r -s -p "Paste the mediator key (not shown): " MKEY; echo
  read -r -s -p "Paste the Claude API key (not shown): " AKEY; echo
  [ ${#MKEY} -ge 16 ] && [ ${#AKEY} -ge 16 ] || { echo "A key is missing or too short: nothing written." >&2; exit 1; }
  {
    printf 'ROOMS_SERVER=%s\n' "$BASE"
    printf 'ROOMS_SERVER_HOST=%s\n' "$HOST"
    printf 'ROOMS_MEDIATOR_KEY=%s\n' "$MKEY"
    printf 'ROOMS_ANTHROPIC_API_KEY=%s\n' "$AKEY"
    printf 'ROOMS_MODEL_MAP=%s\n' "quarantine=haiku,default=sonnet"
    printf 'ROOMS_MAX_USD=%s\n' "12"
  } > "$ENV_FILE"
  unset MKEY AKEY
  chmod 600 "$ENV_FILE"; chown root:root "$ENV_FILE"
  echo "written (mode 600, root only)"
else
  chmod 600 "$ENV_FILE"; chown root:root "$ENV_FILE"
  echo "kept the existing file"
fi

echo "== 6. service, log rotation, health check"
install -m 644 -o root -g root "$HERE/cb-mediator.service" /etc/systemd/system/$SERVICE.service
install -m 644 -o root -g root "$HERE/logrotate.conf" /etc/logrotate.d/$SERVICE
install -m 755 -o root -g root "$HERE/health.sh" /usr/local/bin/cb-mediator-health
systemctl daemon-reload
systemctl enable $SERVICE >/dev/null
if grep -q '=<' "$ENV_FILE"; then
  echo "The env file still holds a <placeholder>. Edit it (sudo nano $ENV_FILE), then: sudo systemctl restart $SERVICE"
  exit 0
fi
systemctl restart $SERVICE
sleep 5
systemctl --no-pager --lines=0 status $SERVICE || true
echo "Done. Check it with: sudo cb-mediator-health"
