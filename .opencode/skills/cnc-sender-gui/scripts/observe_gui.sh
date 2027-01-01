#!/usr/bin/env bash
# Thin wrapper: GUI observability logic lives in scripts.cnc_sender_gui_control.
set -euo pipefail

ROOT="$(git rev-parse --show-toplevel)"
PY="$ROOT/.venv/bin/python"
if [ ! -x "$PY" ]; then
	echo "missing interpreter: $PY" >&2
	exit 1
fi
cd "$ROOT"
exec "$PY" -m scripts.cnc_sender_gui_control observe "$@"
