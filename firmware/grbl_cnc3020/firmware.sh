#!/usr/bin/env bash
# Thin wrapper: firmware freshness check and flashing live in firmware_flash.py.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
PYTHON="$ROOT/.venv/bin/python"
if [ ! -x "$PYTHON" ]; then
	PYTHON=python3
fi
exec "$PYTHON" "$SCRIPT_DIR/firmware_flash.py" "$@"
