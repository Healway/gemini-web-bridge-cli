#!/usr/bin/env bash
# One-click All-in-One Launcher for Linux:
#   1. Ensures local bridge daemon (127.0.0.1:18765) is running
#   2. Ensures dedicated Gemini Engine browser profile is running (off-screen, unthrottled)
#   3. Launches standalone CLI immediately (Companion UI is opened on demand via `/ui`)
#   4. Automatically stops bridge daemon + dedicated browser processes when CLI closes

set -euo pipefail

HIDE_BROWSER=0
WITH_COMPANION=0
NO_COMPANION=0
BROWSER="auto"
CLI_ARGS=()

while [[ $# -gt 0 ]]; do
  case "$1" in
    --hide-browser)
      HIDE_BROWSER=1
      shift
      ;;
    --with-companion)
      WITH_COMPANION=1
      shift
      ;;
    --no-companion)
      NO_COMPANION=1
      shift
      ;;
    --browser)
      BROWSER="${2:-auto}"
      shift 2
      ;;
    --browser=*)
      BROWSER="${1#*=}"
      shift
      ;;
    --)
      shift
      CLI_ARGS+=("$@")
      break
      ;;
    *)
      CLI_ARGS+=("$1")
      shift
      ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
CONFIG_PATH="$ROOT/config.json"
EXAMPLE_CONFIG_PATH="$ROOT/config.example.json"
if [[ ! -f "$CONFIG_PATH" && -f "$EXAMPLE_CONFIG_PATH" ]]; then
  cp "$EXAMPLE_CONFIG_PATH" "$CONFIG_PATH"
fi

VENV_PYTHON="$ROOT/venv/bin/python"
if [[ ! -x "$VENV_PYTHON" ]]; then
  VENV_PYTHON="$(command -v python3)"
fi

CFG_OUTPUT="$("$VENV_PYTHON" - "$CONFIG_PATH" "$ROOT" <<'PY'
import json, pathlib, sys
cfg_path = pathlib.Path(sys.argv[1])
root = pathlib.Path(sys.argv[2])
cfg = {}
if cfg_path.exists():
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception:
        cfg = {}
host = str(cfg.get("host") or "127.0.0.1")
port = int(cfg.get("port") or 18765)
profiles = cfg.get("profiles") or {}
active = str(profiles.get("active") or "default")
root_dir = str(profiles.get("root_dir") or (root / "profiles"))
desired_mode = str(cfg.get("gemini_mode") or "task")
print(host)
print(port)
print(active)
print(root_dir)
print(desired_mode)
PY
)"

BRIDGE_HOST="$(printf '%s\n' "$CFG_OUTPUT" | sed -n '1p')"
BRIDGE_PORT="$(printf '%s\n' "$CFG_OUTPUT" | sed -n '2p')"
ACTIVE_PROFILE="$(printf '%s\n' "$CFG_OUTPUT" | sed -n '3p')"
PROFILES_ROOT="$(printf '%s\n' "$CFG_OUTPUT" | sed -n '4p')"
DESIRED_MODE="$(printf '%s\n' "$CFG_OUTPUT" | sed -n '5p')"
BASE_URL="http://${BRIDGE_HOST}:${BRIDGE_PORT}"

get_health_json() {
  curl --noproxy '*' -fsS --max-time 2 "${BASE_URL}/api/health" 2>/dev/null || true
}

is_ext_connected() {
  local json_str="$1"
  [[ -n "$json_str" ]] && "$VENV_PYTHON" - "$json_str" <<'PY'
import json, sys
try:
    d = json.loads(sys.argv[1])
    sys.exit(0 if d.get("extension_connected") else 1)
except Exception:
    sys.exit(1)
PY
}

# 1. Ensure bridge daemon is up
HEALTH_JSON="$(get_health_json)"
if [[ -z "$HEALTH_JSON" ]]; then
  bash "$SCRIPT_DIR/start-engine.sh" --skip-browser --quiet
  HEALTH_JSON="$(get_health_json)"
fi

# 2. Ensure dedicated Gemini browser engine is running & connected
PROFILE_DIR="$PROFILES_ROOT/$ACTIVE_PROFILE"
ENGINE_PIDS="$(PYTHONPATH="$ROOT" "$VENV_PYTHON" -m bridge.mac_proc find-browser-pids --profile-dir "$PROFILE_DIR" 2>/dev/null || true)"

if [[ -z "$ENGINE_PIDS" ]] && ! is_ext_connected "$HEALTH_JSON"; then
  if [[ "$BROWSER" == "firefox" ]]; then
    bash "$SCRIPT_DIR/start-engine.sh" --profile "$ACTIVE_PROFILE" --browser firefox --quiet >/dev/null
    for _ in $(seq 1 8); do
      sleep 0.5
      H="$(get_health_json)"
      if is_ext_connected "$H"; then
        HEALTH_JSON="$H"
        break
      fi
    done
    if ! is_ext_connected "$HEALTH_JSON"; then
      echo ""
      echo "[Firefox Setup] Quick 3-step activation:"
      echo "  1. In the Firefox 'about:debugging' tab, click 'Load Temporary Add-on...'"
      echo "  2. Select: $ROOT/extension-firefox/manifest.json"
      echo "  3. Switch to the Gemini tab and sign into Google (first time only)"
      echo ""
      printf "Waiting for extension to connect (or press Enter to open CLI now)... "
      for _ in $(seq 1 240); do
        H="$(get_health_json)"
        if is_ext_connected "$H"; then
          HEALTH_JSON="$H"
          echo ""
          echo "[Firefox Setup] Extension connected!"
          break
        fi
        if read -r -t 0.5 _ 2>/dev/null; then
          echo ""
          break
        fi
      done
    fi
  else
    bash "$SCRIPT_DIR/start-engine.sh" --profile "$ACTIVE_PROFILE" --browser "$BROWSER" --off-screen --quiet >/dev/null
    for _ in $(seq 1 24); do
      sleep 0.5
      H="$(get_health_json)"
      if is_ext_connected "$H"; then
        HEALTH_JSON="$H"
        break
      fi
    done
  fi
fi

# Always hide dedicated browser window in the background on startup (best-effort; skip if Firefox still waiting)
if [[ "$BROWSER" != "firefox" ]] || is_ext_connected "$HEALTH_JSON"; then
  curl --noproxy '*' -fsS --max-time 5 \
    -X POST "${BASE_URL}/api/browser/visibility" \
    -H "Content-Type: application/json" \
    -d '{"action":"hide"}' >/dev/null 2>&1 || true
fi

# 3. Companion mini-window is opened on demand via `/ui` (or pass --with-companion)
if [[ "$WITH_COMPANION" -eq 1 && "$NO_COMPANION" -eq 0 ]]; then
  COMP_DIR="$PROFILES_ROOT/_companion"
  COMP_PIDS="$(PYTHONPATH="$ROOT" "$VENV_PYTHON" -m bridge.mac_proc find-browser-pids --profile-dir "$COMP_DIR" 2>/dev/null || true)"
  if [[ -z "$COMP_PIDS" ]]; then
    bash "$SCRIPT_DIR/open-companion.sh"
  fi
fi

# Brief settle wait so auto-switch to default Task mode completes before CLI banner renders
if [[ "$DESIRED_MODE" == "task" ]]; then
  for _ in $(seq 1 10); do
    STATE_JSON="$(curl --noproxy '*' -fsS --max-time 1 "${BASE_URL}/api/state" 2>/dev/null || true)"
    if [[ -n "$STATE_JSON" ]] && "$VENV_PYTHON" - "$STATE_JSON" <<'PY'
import json, sys
try:
    st = json.loads(sys.argv[1])
    ext = st.get("extension") or {}
    sys.exit(0 if ext.get("chat_mode") == "Task" else 1)
except Exception:
    sys.exit(1)
PY
    then
      break
    fi
    sleep 0.3
  done
fi

# 4. Launch standalone dedicated Bridge CLI (auto-stops all bridge & dedicated browser processes on exit)
CLEANUP_DONE=0
cleanup() {
  if [[ "$CLEANUP_DONE" -eq 0 ]]; then
    CLEANUP_DONE=1
    bash "$SCRIPT_DIR/stop-all.sh" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT HUP TERM

EXIT_CODE=0
if [[ ${#CLI_ARGS[@]} -gt 0 ]]; then
  bash "$SCRIPT_DIR/start-bridge-cli.sh" "${CLI_ARGS[@]}" || EXIT_CODE=$?
else
  bash "$SCRIPT_DIR/start-bridge-cli.sh" || EXIT_CODE=$?
fi

exit "$EXIT_CODE"
