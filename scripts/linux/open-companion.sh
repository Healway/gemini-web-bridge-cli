#!/usr/bin/env bash
# Open the Companion Control Panel mini-window on Linux.

set -euo pipefail

BROWSER="chrome"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --browser)
      BROWSER="${2:-chrome}"
      shift 2
      ;;
    *)
      echo "[Companion] Unknown argument: $1" >&2
      exit 2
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
p = pathlib.Path(sys.argv[1])
root = pathlib.Path(sys.argv[2])
cfg = {}
if p.exists():
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        cfg = {}
profiles = cfg.get("profiles") or {}
print(str(cfg.get("host") or "127.0.0.1"))
print(int(cfg.get("port") or 18765))
print(str(profiles.get("root_dir") or (root / "profiles")))
PY
)"

BRIDGE_HOST="$(printf '%s\n' "$CFG_OUTPUT" | sed -n '1p')"
BRIDGE_PORT="$(printf '%s\n' "$CFG_OUTPUT" | sed -n '2p')"
PROFILES_ROOT="$(printf '%s\n' "$CFG_OUTPUT" | sed -n '3p')"
BASE_URL="http://${BRIDGE_HOST}:${BRIDGE_PORT}"

if ! curl --noproxy '*' -fsS --max-time 2 "${BASE_URL}/api/health" >/dev/null 2>&1; then
  bash "$SCRIPT_DIR/start-engine.sh" --skip-browser
fi

resolve_bin() {
  local cand="$1"
  if [[ "$cand" == /* ]]; then
    [[ -x "$cand" ]] && { printf '%s\n' "$cand"; return 0; }
    return 1
  fi
  if command -v "$cand" >/dev/null 2>&1; then
    command -v "$cand"
    return 0
  fi
  local dir
  for dir in /usr/bin /usr/local/bin /snap/bin; do
    if [[ -x "$dir/$cand" ]]; then
      printf '%s\n' "$dir/$cand"
      return 0
    fi
  done
  return 1
}

CHROME_CANDS=("google-chrome" "google-chrome-stable" "/opt/google/chrome/chrome")
CHROMIUM_CANDS=("chromium" "chromium-browser")
BRAVE_CANDS=("brave-browser" "/opt/brave.com/brave/brave")
EDGE_CANDS=("microsoft-edge" "microsoft-edge-stable" "/opt/microsoft/msedge/msedge")
FIREFOX_CANDS=("firefox" "firefox-developer-edition")

case "$BROWSER" in
  firefox)
    ORDER=("${FIREFOX_CANDS[@]}")
    ;;
  edge)
    ORDER=("${EDGE_CANDS[@]}" "${CHROME_CANDS[@]}" "${CHROMIUM_CANDS[@]}" "${BRAVE_CANDS[@]}")
    ;;
  chromium)
    ORDER=("${CHROMIUM_CANDS[@]}" "${CHROME_CANDS[@]}" "${BRAVE_CANDS[@]}" "${EDGE_CANDS[@]}")
    ;;
  brave)
    ORDER=("${BRAVE_CANDS[@]}" "${CHROME_CANDS[@]}" "${CHROMIUM_CANDS[@]}" "${EDGE_CANDS[@]}")
    ;;
  *)
    ORDER=("${CHROME_CANDS[@]}" "${CHROMIUM_CANDS[@]}" "${BRAVE_CANDS[@]}" "${EDGE_CANDS[@]}")
    ;;
esac

BROWSER_EXE=""
for c in "${ORDER[@]}"; do
  resolved="$(resolve_bin "$c" || true)"
  if [[ -n "$resolved" ]]; then
    BROWSER_EXE="$resolved"
    break
  fi
done

if [[ -z "$BROWSER_EXE" ]]; then
  if command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$BASE_URL" >/dev/null 2>&1 &
    echo "[Companion] Opened in default browser: $BASE_URL"
    exit 0
  fi
  echo "[Companion] No browser or xdg-open found; open manually: $BASE_URL" >&2
  exit 1
fi

COMPANION_PROFILE="$PROFILES_ROOT/_companion"
mkdir -p "$COMPANION_PROFILE"

if [[ "$BROWSER" == "firefox" ]]; then
  nohup "$BROWSER_EXE" \
    --profile "$COMPANION_PROFILE" \
    --no-remote \
    "$BASE_URL" \
    >/dev/null 2>&1 </dev/null &
else
  nohup "$BROWSER_EXE" \
    "--user-data-dir=$COMPANION_PROFILE" \
    "--app=$BASE_URL" \
    "--window-size=460,760" \
    "--no-first-run" \
    "--no-default-browser-check" \
    >/dev/null 2>&1 </dev/null &
fi

echo "[Companion] Opened mini-window for $BASE_URL"
