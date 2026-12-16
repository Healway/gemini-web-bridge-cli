#!/usr/bin/env bash
# One-click portable installer for Gemini Web Local Bridge CLI (macOS & Linux).
# Creates local venv, installs dependencies, initializes config.json from config.example.json,
# clears macOS quarantine attributes on bundled launchers, and optionally creates a Desktop shortcut.

set -euo pipefail

OS_NAME="$(uname -s)"
if [[ "$OS_NAME" == "Darwin" ]]; then
  export PATH="/opt/homebrew/bin:/usr/local/bin:${PATH:-/usr/bin:/bin:/usr/sbin:/sbin}"
fi

CREATE_DESKTOP_SHORTCUT=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --create-desktop-shortcut)
      CREATE_DESKTOP_SHORTCUT=1
      shift
      ;;
    *)
      echo "[Install] Unknown argument: $1" >&2
      echo "Usage: ./install.sh [--create-desktop-shortcut]" >&2
      exit 2
      ;;
  esac
done

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="$ROOT/venv"
VENV_PYTHON="$VENV_DIR/bin/python"
CONFIG_PATH="$ROOT/config.json"
EXAMPLE_CONFIG_PATH="$ROOT/config.example.json"

echo "[Install] Project root: $ROOT"

if ! command -v python3 >/dev/null 2>&1; then
  echo "[Install] Error: python3 not found. Please install Python 3.10+ (e.g., via https://www.python.org/ or 'brew install python')." >&2
  exit 1
fi

if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
  PY_VER="$(python3 -c 'import sys; print(".".join(map(str, sys.version_info[:3])))')"
  echo "[Install] Error: Python 3.10+ is required, but found Python $PY_VER." >&2
  exit 1
fi

if [[ ! -x "$VENV_PYTHON" ]]; then
  echo "[Install] Creating Python virtual environment in $VENV_DIR..."
  python3 -m venv "$VENV_DIR"
fi

echo "[Install] Upgrading pip and installing dependencies from requirements.txt..."
"$VENV_PYTHON" -m pip install --upgrade pip >/dev/null
"$VENV_PYTHON" -m pip install -r "$ROOT/requirements.txt"

if [[ ! -f "$CONFIG_PATH" && -f "$EXAMPLE_CONFIG_PATH" ]]; then
  cp "$EXAMPLE_CONFIG_PATH" "$CONFIG_PATH"
  echo "[Install] Created config.json from config.example.json"
fi

if [[ "$OS_NAME" == "Linux" ]]; then
  chmod +x "$ROOT/install.sh" "$ROOT"/scripts/linux/*.sh 2>/dev/null || true

  if [[ "$CREATE_DESKTOP_SHORTCUT" -eq 1 ]]; then
    APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
    mkdir -p "$APPS_DIR"
    SHORTCUT_PATH="$APPS_DIR/Gemini-Web-CLI.desktop"
    cat >"$SHORTCUT_PATH" <<EOF
[Desktop Entry]
Version=1.0
Type=Application
Name=Gemini Web CLI
Comment=Launch Gemini Web Local Bridge CLI
Exec=bash -lc "cd '$ROOT' && exec bash ./scripts/linux/launch-all.sh"
Terminal=true
Categories=Development;Utility;
EOF
    chmod +x "$SHORTCUT_PATH"
    if command -v update-desktop-database >/dev/null 2>&1; then
      update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
    fi
    echo "[Install] Created application launcher: $SHORTCUT_PATH"
  fi

  echo ""
  echo "[Install] Done! Next steps (Linux):"
  echo "  1. Start via './scripts/linux/launch-all.sh'."
  echo "  2. On first run, type '/browser' in the CLI to bring up the dedicated Edge/Chrome/Chromium window,"
  echo "     sign into https://gemini.google.com/app, and load the unpacked extension at:"
  echo "     $ROOT/extension"
  echo "     (Edge: edge://extensions -> Developer Mode -> Load unpacked; Chrome/Chromium: chrome://extensions)"
  echo "  3. Type '/browser' again to minimize/hide the browser window in the background."
  echo "  4. Note on '/browser' hide/show on Linux:"
  echo "     Requires an X11 session (or XWayland DISPLAY) with 'xdotool' or 'wmctrl' installed."
else
  chmod +x "$ROOT/install.sh" "$ROOT"/scripts/mac/*.sh "$ROOT/启动-Gemini网页CLI.command" "$ROOT/停止全部.command" 2>/dev/null || true

  # Best-effort clear Gatekeeper quarantine flag so Finder double-click works smoothly
  if command -v xattr >/dev/null 2>&1; then
    xattr -d com.apple.quarantine "$ROOT/install.sh" "$ROOT"/scripts/mac/*.sh "$ROOT/启动-Gemini网页CLI.command" "$ROOT/停止全部.command" 2>/dev/null || true
  fi

  if [[ "$CREATE_DESKTOP_SHORTCUT" -eq 1 ]]; then
    DESKTOP_DIR="$HOME/Desktop"
    mkdir -p "$DESKTOP_DIR"
    SHORTCUT_PATH="$DESKTOP_DIR/Gemini-Web-CLI.command"
    cat >"$SHORTCUT_PATH" <<EOF
#!/usr/bin/env bash
export PATH="/opt/homebrew/bin:/usr/local/bin:\${PATH:-/usr/bin:/bin:/usr/sbin:/sbin}"
cd "$ROOT"
exec bash "./scripts/mac/launch-all.sh" "\$@"
EOF
    chmod +x "$SHORTCUT_PATH"
    if command -v xattr >/dev/null 2>&1; then
      xattr -d com.apple.quarantine "$SHORTCUT_PATH" 2>/dev/null || true
    fi
    echo "[Install] Created Desktop shortcut: $SHORTCUT_PATH"
  fi

  echo ""
  echo "[Install] Done! Next steps (macOS):"
  echo "  1. Start via './scripts/mac/launch-all.sh' or double-click '启动-Gemini网页CLI.command' in Finder."
  echo "  2. On first run, type '/browser' in the CLI to bring up the dedicated Edge/Chrome window,"
  echo "     sign into https://gemini.google.com/app, and load the unpacked extension at:"
  echo "     $ROOT/extension"
  echo "     (Edge: edge://extensions -> Developer Mode -> Load unpacked; Chrome 137+: chrome://extensions)"
  echo "  3. Type '/browser' again to hide the browser window in the background (Dock icon stays visible on macOS)."
  echo "  4. Note on '/browser' hide/show on macOS:"
  echo "     Grant Accessibility & Automation (System Events) permissions if prompted:"
  echo "     System Settings -> Privacy & Security -> Accessibility / Automation."
fi
