#!/usr/bin/env bash
# Thin wrapper: GUI lifecycle logic lives in scripts.cnc_sender_gui_control.
set -euo pipefail

ROOT="$(git rev-parse --show-toplevel)"
PY="$ROOT/.venv/bin/python"
if [ ! -x "$PY" ]; then
	echo "missing interpreter: $PY" >&2
	exit 1
fi
cd "$ROOT"
if [ "$#" -gt 0 ]; then
	exec "$PY" -m scripts.cnc_sender_gui_control restart --log "$1"
fi
exec "$PY" -m scripts.cnc_sender_gui_control restart
