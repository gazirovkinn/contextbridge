#!/usr/bin/env bash
# ContextBridge entry point: ./run.sh demo|test|eval|web [extra args]
set -euo pipefail
cd "$(dirname "$0")"
cmd="${1:-help}"; shift || true

ensure_env() { uv sync --quiet; }

case "$cmd" in
  demo)
    ensure_env
    uv run cb demo "$@"            # B3 fills contextbridge.negotiation.orchestrator (demo mode)
    ;;
  test)
    ensure_env
    # both suites always run; the exit code is non-zero if either failed
    py=0; js=0
    CB_FORBID_LIVE=1 uv run pytest -q "$@" || py=$?
    if [ -d web/tests ]; then
      node --test web/tests/ || js=$?
    fi
    echo "run.sh test: pytest exit $py, node exit $js"
    [ "$py" -eq 0 ] && [ "$js" -eq 0 ]
    ;;
  eval)
    ensure_env
    uv run cb eval "$@"            # B4 fills eval/run_all.py
    ;;
  web)
    ensure_env
    uv run cb web "$@"             # B3 fills contextbridge.web_server (127.0.0.1:8765)
    ;;
  *)
    echo "usage: ./run.sh demo|test|eval|web [args]"
    [ "$cmd" = "help" ] && exit 0 || exit 2
    ;;
esac
