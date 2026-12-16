#!/usr/bin/env bash
# Stop the local Gemini Web Bridge daemon on Linux safely.
# Verifies process identity (cmdline + project ownership) before sending any signal.

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
CONFIG_PATH="$ROOT/config.json"
PID_FILE="$ROOT/logs/bridge.pid"

VENV_PYTHON="$ROOT/venv/bin/python"
if [[ ! -x "$VENV_PYTHON" ]]; then
  VENV_PYTHON="$(command -v python3 || true)"
fi

BRIDGE_PORT=18765
if [[ -f "$CONFIG_PATH" && -n "${VENV_PYTHON:-}" ]]; then
  BRIDGE_PORT="$("$VENV_PYTHON" - "$CONFIG_PATH" <<'PY'
import json, pathlib, sys
try:
    cfg = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
    print(int(cfg.get("port") or 18765))
except Exception:
    print(18765)
PY
)"
fi

STOPPED=()
ATTEMPTED=()
SKIPPED_MSGS=()
STATUS=0

get_listen_pids() {
  local port="$1"
  if command -v lsof >/dev/null 2>&1; then
    lsof -tiTCP:"$port" -sTCP:LISTEN 2>/dev/null || true
  elif command -v ss >/dev/null 2>&1; then
    ss -tlnp "sport = :$port" 2>/dev/null | grep -oE 'pid=[0-9]+' | cut -d= -f2 | sort -u || true
  fi
}

stop_pid_gracefully() {
  local pid="$1"
  if kill -0 "$pid" 2>/dev/null; then
    kill -TERM "$pid" 2>/dev/null || return 1
    for _ in 1 2 3 4 5 6 7 8; do
      sleep 0.15
      if ! kill -0 "$pid" 2>/dev/null; then
        return 0
      fi
    done
    return 1
  fi
  return 0
}

verify_bridge_pid() {
  local pid="$1"
  if [[ -z "${VENV_PYTHON:-}" ]]; then
    return 2
  fi
  local rc=0
  PYTHONPATH="$ROOT" "$VENV_PYTHON" -m bridge.mac_proc verify-bridge-pid --root "$ROOT" --pid "$pid" >/dev/null 2>&1 || rc=$?
  return "$rc"
}

stop_verified_bridge() {
  local pid="$1"
  ATTEMPTED+=("$pid")
  if stop_pid_gracefully "$pid"; then
    STOPPED+=("$pid")
    return 0
  fi
  SKIPPED_MSGS+=("[Bridge] Warning: Could not confirm that PID $pid exited after requesting shutdown.")
  STATUS=1
  return 1
}

if [[ -f "$PID_FILE" ]]; then
  PID_TEXT="$(tr -d '[:space:]' < "$PID_FILE" 2>/dev/null || true)"
  if [[ "$PID_TEXT" =~ ^[0-9]+$ ]]; then
    VRC=0
    verify_bridge_pid "$PID_TEXT" || VRC=$?
    if [[ "$VRC" -eq 0 ]]; then
      if stop_verified_bridge "$PID_TEXT"; then
        rm -f "$PID_FILE"
      fi
    elif [[ "$VRC" -eq 1 ]]; then
      echo "[Bridge] Cleaned up stale bridge.pid (PID $PID_TEXT is no longer running)."
      rm -f "$PID_FILE"
    else
      SKIPPED_MSGS+=("[Bridge] Warning: bridge.pid points to PID $PID_TEXT which does not belong to this project's bridge.server; kept running.")
      rm -f "$PID_FILE"
    fi
  else
    echo "[Bridge] Cleaned up invalid bridge.pid."
    rm -f "$PID_FILE"
  fi
fi

# Check listening process on BRIDGE_PORT and stop ONLY if verified as THIS project's bridge.server
LISTEN_PIDS="$(get_listen_pids "$BRIDGE_PORT")"
for pid in $LISTEN_PIDS; do
  ALREADY=0
  for s in "${ATTEMPTED[@]+"${ATTEMPTED[@]}"}"; do
    if [[ "$s" == "$pid" ]]; then
      ALREADY=1
      break
    fi
  done
  if [[ "$ALREADY" -eq 1 ]]; then
    continue
  fi
  VRC=0
  verify_bridge_pid "$pid" || VRC=$?
  if [[ "$VRC" -eq 0 ]]; then
    stop_verified_bridge "$pid" || true
  elif [[ "$VRC" -eq 2 ]]; then
    SKIPPED_MSGS+=("[Bridge] Warning: Port $BRIDGE_PORT is occupied by an unrelated process (PID $pid); kept running.")
  fi
done

for msg in "${SKIPPED_MSGS[@]+"${SKIPPED_MSGS[@]}"}"; do
  echo "$msg" >&2
done

if [[ ${#STOPPED[@]} -gt 0 ]]; then
  echo "[Bridge] Stopped bridge daemon PID(s): ${STOPPED[*]}"
elif [[ ${#SKIPPED_MSGS[@]} -eq 0 ]]; then
  echo "[Bridge] No running bridge daemon found on 127.0.0.1:${BRIDGE_PORT}."
fi
exit "$STATUS"
