#!/usr/bin/env bash
# Gracefully stop the local bridge daemon AND close only the dedicated Gemini Bridge browser windows
# (strictly filters by browser executable + --user-data-dir inside project profiles_root; never touches normal Chrome/Edge).

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
CONFIG_PATH="$ROOT/config.json"

STATUS=0
bash "$SCRIPT_DIR/stop-bridge.sh" || STATUS=$?

VENV_PYTHON="$ROOT/venv/bin/python"
if [[ ! -x "$VENV_PYTHON" ]]; then
  VENV_PYTHON="$(command -v python3 || true)"
fi

if [[ -z "${VENV_PYTHON:-}" ]]; then
  echo "[Stop-All] python3 not found; skipped dedicated browser cleanup."
  exit "$STATUS"
fi

PROFILES_ROOT="$("$VENV_PYTHON" - "$CONFIG_PATH" "$ROOT" <<'PY'
import json, pathlib, sys
cfg_path = pathlib.Path(sys.argv[1])
root = pathlib.Path(sys.argv[2])
root_dir = ""
if cfg_path.exists():
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        root_dir = str((cfg.get("profiles") or {}).get("root_dir") or "").strip()
    except Exception:
        root_dir = ""
print(root_dir or str(root / "profiles"))
PY
)"

MATCHING_PIDS="$(PYTHONPATH="$ROOT" "$VENV_PYTHON" -m bridge.mac_proc find-browser-pids --profiles-root "$PROFILES_ROOT" 2>/dev/null || true)"

if [[ -n "$MATCHING_PIDS" ]]; then
  for pid in $MATCHING_PIDS; do
    kill -TERM "$pid" 2>/dev/null || true
  done
  sleep 1.2
  for pid in $MATCHING_PIDS; do
    if kill -0 "$pid" 2>/dev/null; then
      echo "[Stop-All] Could not confirm that browser PID $pid exited after requesting shutdown." >&2
      STATUS=1
    else
      echo "[Stop-All] Closed dedicated Gemini browser (PID $pid)."
    fi
  done
else
  echo "[Stop-All] No dedicated Gemini browser windows running."
fi
exit "$STATUS"
