#!/usr/bin/env bash
# Thin wrapper: the build logic lives in grbl_build.py, tested under tests/firmware.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
PYTHON="$ROOT/.venv/bin/python"
if [ ! -x "$PYTHON" ]; then
	PYTHON=python3
fi
exec "$PYTHON" "$SCRIPT_DIR/grbl_build.py" "$@"
