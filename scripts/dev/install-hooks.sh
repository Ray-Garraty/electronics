#!/usr/bin/env bash
# Thin wrapper: hook installation logic lives in scripts.dev.install_hooks.
set -euo pipefail

if ! ROOT="$(git rev-parse --show-toplevel 2>/dev/null)"; then
	echo "FAIL: not a git repository" >&2
	exit 1
fi

cd "$ROOT"
exec python3 -m scripts.dev.install_hooks
