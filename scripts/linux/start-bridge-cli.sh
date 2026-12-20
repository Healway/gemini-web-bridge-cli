#!/usr/bin/env bash
# Launch the standalone, self-contained Gemini Web Bridge CLI on Linux.

set -euo pipefail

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

CFG_OUTPUT="$("$VENV_PYTHON" - "$CONFIG_PATH" <<'PY'
import json, pathlib, sys
p = pathlib.Path(sys.argv[1])
cfg = {}
if p.exists():
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        cfg = {}
print(str(cfg.get("host") or "127.0.0.1"))
print(int(cfg.get("port") or 18765))
PY
)"

BRIDGE_HOST="$(printf '%s\n' "$CFG_OUTPUT" | sed -n '1p')"
BRIDGE_PORT="$(printf '%s\n' "$CFG_OUTPUT" | sed -n '2p')"
BASE_URL="http://${BRIDGE_HOST}:${BRIDGE_PORT}"

if ! curl --noproxy '*' -fsS --max-time 2 "${BASE_URL}/api/health" >/dev/null 2>&1; then
  bash "$SCRIPT_DIR/start-engine.sh" --skip-browser
fi

export GEMINI_BRIDGE_ROOT="$ROOT"
export PYTHONUTF8=1
exec "$VENV_PYTHON" -m bridge.cli "$@"
