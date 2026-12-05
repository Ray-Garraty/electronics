#!/usr/bin/env bash
# Thin entry point. All gate logic lives in scripts.checks.gate.
set -euo pipefail

if ! ROOT="$(git rev-parse --show-toplevel 2>/dev/null)"; then
	echo "FAIL: not a git repository" >&2
	exit 1
fi

PY="$ROOT/.venv/bin/python"
if [ ! -x "$PY" ]; then
	echo "FAIL: dev environment is missing; run scripts/provision/dev_pc/toolchain.sh dev" >&2
	exit 1
fi

cd "$ROOT"
exec "$PY" -m scripts.checks.gate "$@"
