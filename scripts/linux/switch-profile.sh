#!/usr/bin/env bash
# Switch active Gemini Web profile on Linux and launch its isolated browser engine.

set -euo pipefail

PROFILE=""
LABEL=""
MCP_APP_NAME=""
CHIP_QUERY=""
BROWSER="auto"
SKIP_CONFIG_WRITE=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --profile)
      PROFILE="${2:-}"
      shift 2
      ;;
    --label)
      LABEL="${2:-}"
      shift 2
      ;;
    --mcp-app-name)
      MCP_APP_NAME="${2:-}"
      shift 2
      ;;
    --chip-query)
      CHIP_QUERY="${2:-}"
      shift 2
      ;;
    --browser)
      BROWSER="${2:-auto}"
      shift 2
      ;;
    --skip-config-write)
      SKIP_CONFIG_WRITE=1
      shift
      ;;
    *)
      echo "[Profile] Unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

if [[ -z "$PROFILE" ]]; then
  echo "[Profile] Error: --profile <id> is required." >&2
  exit 2
fi

if [[ ! "$PROFILE" =~ ^[a-zA-Z0-9_-]{1,32}$ ]]; then
  echo "[Profile] Error: Invalid profile id '$PROFILE'. Use 1-32 characters of letters, digits, '-' or '_'." >&2
  exit 2
fi

case "$BROWSER" in
  auto|edge|chrome|chromium|brave|firefox) ;;
  *)
    echo "[Profile] Error: Invalid --browser '$BROWSER'. Must be auto, edge, chrome, chromium, brave, or firefox." >&2
    exit 2
    ;;
esac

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

if [[ "$SKIP_CONFIG_WRITE" -eq 0 ]]; then
  "$VENV_PYTHON" - "$CONFIG_PATH" "$ROOT" "$PROFILE" "$LABEL" "$MCP_APP_NAME" "$CHIP_QUERY" <<'PY'
import json, pathlib, sys
cfg_path = pathlib.Path(sys.argv[1])
root = pathlib.Path(sys.argv[2])
profile_id, label, mcp_app_name, chip_query = sys.argv[3], sys.argv[4], sys.argv[5], sys.argv[6]

cfg = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.exists() else {}
profiles = cfg.setdefault("profiles", {
    "root_dir": str(root / "profiles"),
    "active": profile_id,
    "items": {},
})
items = profiles.setdefault("items", {})
if profile_id not in items:
    mcp = cfg.get("mcp_prefix") or {}
    items[profile_id] = {
        "label": label or profile_id,
        "mcp_app_name": mcp_app_name or str(mcp.get("app_name") or "Local Shell Mcp"),
        "chip_query": chip_query or str(mcp.get("chip_query") or "Local"),
    }
profiles["active"] = profile_id
cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY
  echo "[Profile] Active profile set to '$PROFILE'"
fi

bash "$SCRIPT_DIR/start-engine.sh" --profile "$PROFILE" --browser "$BROWSER"
