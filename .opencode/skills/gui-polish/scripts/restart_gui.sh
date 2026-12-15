#!/usr/bin/env bash
# Restart the pcb-sender GUI detached in the background, one instance only.
#
# The kill uses `ps` + `comm` filtering, not `pkill -f`: a `pkill -f` pattern
# also matches the very shell that runs it and kills the caller.
set -euo pipefail

ROOT="$(git rev-parse --show-toplevel)"
PY="$ROOT/.venv/bin/python"
LOG="${1:-/tmp/opencode/cnc_sender_gui.log}"

pid="$(ps -eo pid,comm,args | awk '$2 ~ /python/ && $0 ~ /tools[.]cnc_sender[.]gui/ {print $1; exit}')"
if [ -n "$pid" ]; then
	kill "$pid" 2>/dev/null || true
	sleep 1
fi

cd "$ROOT"
setsid nohup "$PY" -m tools.cnc_sender.gui >"$LOG" 2>&1 </dev/null &
disown
sleep 2

ps -eo pid,comm,args | awk '$2 ~ /python/ && $0 ~ /tools[.]cnc_sender[.]gui/ {print "RUNNING pid", $1}'
