#!/usr/bin/env bash
# Thin wrapper: the build logic lives in grbl_build.py, tested under tests/firmware.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$SCRIPT_DIR/grbl_build.py" "$@"
