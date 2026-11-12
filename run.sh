#!/usr/bin/env bash
# PlayBoosted from source on Ubuntu/Debian. First run creates a venv and installs dependencies.
set -e
cd "$(dirname "$(readlink -f "$0")")"
VENV="${XDG_DATA_HOME:-$HOME/.local/share}/PlayBoosted/venv"

if ! command -v python3 >/dev/null; then
  echo "python3 not found. Install: sudo apt install python3 python3-venv python3-pip"; exit 1
fi
if [ ! -x "$VENV/bin/python" ]; then
  echo "First run: creating environment, this takes 1-2 minutes..."
  python3 -m venv "$VENV" || { echo "Install: sudo apt install python3-venv"; exit 1; }
  "$VENV/bin/python" -m pip install --upgrade pip >/dev/null
  "$VENV/bin/python" -m pip install -r requirements.txt || { echo "pip install failed (check internet)"; exit 1; }
fi
# Qt needs libxcb-cursor0 for the xcb platform plugin
if ! ldconfig -p 2>/dev/null | grep -q libxcb-cursor; then
  echo "Missing library. Install: sudo apt install libxcb-cursor0 libxkbcommon-x11-0 libegl1"
fi
# Overlay stays on top and the hotkey works through X11/XWayland
if [ -n "$DISPLAY" ] && [ -z "$QT_QPA_PLATFORM" ]; then export QT_QPA_PLATFORM=xcb; fi
exec "$VENV/bin/python" main.py "$@"
