#!/usr/bin/env bash
# One-click safe upgrader for Gemini Web Bridge CLI (Linux).
# Stops running bridge/dedicated browser safely, pulls latest main via fast-forward only,
# updates venv dependencies when requirements.txt changed (or --force-pip),
# and preserves 100% of profiles/, config.json, secrets.json, goals/, and handoffs/.

set -euo pipefail

BRANCH="main"
FORCE_PIP=0
SKIP_STOP=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --branch)
      BRANCH="${2:-main}"
      shift 2
      ;;
    --force-pip)
      FORCE_PIP=1
      shift
      ;;
    --skip-stop)
      SKIP_STOP=1
      shift
      ;;
    *)
      echo "[Update] Unknown argument: $1" >&2
      echo "Usage: ./scripts/linux/update.sh [--branch main] [--force-pip] [--skip-stop]" >&2
      exit 2
      ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
VENV_PYTHON="$ROOT/venv/bin/python"
CACHE_FILE="$ROOT/logs/update_check.json"

echo "[Update] Project root: $ROOT"

if [[ ! -d "$ROOT/.git" ]]; then
  echo "[Update] Error: This directory is not a Git repository." >&2
  echo "[Update] Download the latest release from https://github.com/Krittof/gemini-web-bridge-cli/releases/latest" >&2
  exit 1
fi

cd "$ROOT"

DIRTY="$(git status --porcelain --untracked-files=no)"
if [[ -n "$DIRTY" ]]; then
  echo "[Update] Aborted: local tracked files have uncommitted changes:" >&2
  echo "$DIRTY" >&2
  echo "[Update] Run 'git stash' first, then re-run ./scripts/linux/update.sh." >&2
  exit 1
fi

if [[ "$SKIP_STOP" -eq 0 && -f "$SCRIPT_DIR/stop-all.sh" ]]; then
  echo "[Update] Stopping running bridge & dedicated browser safely..."
  bash "$SCRIPT_DIR/stop-all.sh" >/dev/null 2>&1 || true
fi

OLD_HEAD="$(git rev-parse HEAD)"
echo "[Update] Fetching origin/$BRANCH..."
git fetch origin "$BRANCH"

echo "[Update] Fast-forwarding branch '$BRANCH'..."
git pull --ff-only origin "$BRANCH"

NEW_HEAD="$(git rev-parse HEAD)"
rm -f "$CACHE_FILE" 2>/dev/null || true

if [[ "$OLD_HEAD" == "$NEW_HEAD" ]]; then
  echo "[Update] Already up to date (${OLD_HEAD:0:8})."
  if [[ "$FORCE_PIP" -eq 0 ]]; then
    exit 0
  fi
fi

CHANGED_FILES=""
if [[ "$OLD_HEAD" != "$NEW_HEAD" ]]; then
  CHANGED_FILES="$(git diff --name-only "$OLD_HEAD" "$NEW_HEAD")"
  FILE_COUNT="$(printf '%s\n' "$CHANGED_FILES" | grep -c . || true)"
  echo "[Update] Updated ${OLD_HEAD:0:8} -> ${NEW_HEAD:0:8} (${FILE_COUNT} files)."
fi

chmod +x "$ROOT/install.sh" "$ROOT"/scripts/linux/*.sh 2>/dev/null || true

if [[ "$FORCE_PIP" -eq 1 ]] || printf '%s\n' "$CHANGED_FILES" | grep -qx "requirements.txt"; then
  if [[ -x "$VENV_PYTHON" ]]; then
    echo "[Update] Syncing Python dependencies from requirements.txt..."
    "$VENV_PYTHON" -m pip install -r "$ROOT/requirements.txt"
  else
    echo "[Update] Warning: venv not found. Run ./install.sh to initialize venv." >&2
  fi
fi

echo "[Update] Preserved profiles/, config.json, secrets.json, goals/, and handoffs/."
if printf '%s\n' "$CHANGED_FILES" | grep -q "^extension/"; then
  echo ""
  echo "[Update] NOTE: extension/ files were updated!"
  echo "  After starting CLI, type '/reload' to hot-reload the extension (or click Reload in edge://extensions)."
fi
echo "[Update] Done! Launch via ./scripts/linux/launch-all.sh."
