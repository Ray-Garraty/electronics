#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
module="tools.cnc_sender.gui"
python="$repo_root/.venv/bin/python"
log="${PCB_SENDER_GUI_LOG:-/tmp/opencode/pcb-sender-gui.log}"
pidfile="${PCB_SENDER_GUI_PID:-/tmp/opencode/pcb-sender-gui.pid}"
start_timeout="${PCB_SENDER_GUI_TIMEOUT:-8}"
display="${DISPLAY:-:0}"
window_title="pcb-sender"

if [[ "${1:-}" == "--timeout" && -n "${2:-}" ]]; then
	start_timeout="$2"
fi

if [[ ! -x "$python" ]]; then
	echo "missing interpreter: $python" >&2
	exit 1
fi
mkdir -p -- "$(dirname -- "$log")" "$(dirname -- "$pidfile")"

cmdline_of() { tr '\0' ' ' <"/proc/$1/cmdline" 2>/dev/null || true; }

is_gui_pid() {
	local pid="$1"
	[[ "$pid" =~ ^[0-9]+$ ]] || return 1
	kill -0 "$pid" 2>/dev/null || return 1
	cmdline_of "$pid" | grep -qF -- "$module"
}

terminate() {
	local pid="$1"
	is_gui_pid "$pid" || return 0
	kill -TERM -- "-$pid" 2>/dev/null || kill -TERM -- "$pid" 2>/dev/null || true
	local _
	for _ in $(seq 1 30); do
		is_gui_pid "$pid" || return 0
		sleep 0.1
	done
	kill -KILL -- "-$pid" 2>/dev/null || kill -KILL -- "$pid" 2>/dev/null || true
}

kill_all() {
	local pid
	if [[ -f "$pidfile" ]]; then
		pid="$(cat -- "$pidfile" 2>/dev/null || true)"
		terminate "${pid:-}"
		rm -f -- "$pidfile"
	fi
	while IFS= read -r pid; do
		[[ -n "$pid" ]] || continue
		[[ "$pid" == "$$" ]] && continue
		terminate "$pid"
	done < <(pgrep -f -- "$module" 2>/dev/null || true)
}

wait_for_window() {
	local deadline=$((SECONDS + start_timeout))
	while ((SECONDS < deadline)); do
		if DISPLAY="$display" timeout 2 xwininfo -root -tree 2>/dev/null | grep -qi -- "$window_title"; then
			return 0
		fi
		sleep 0.3
	done
	return 1
}

kill_all
cd -- "$repo_root"
: >"$log"
setsid env DISPLAY="$display" "$python" -m "$module" >>"$log" 2>&1 </dev/null &
launcher_pid=$!

pid=""
for _ in $(seq 1 40); do
	if is_gui_pid "$launcher_pid"; then
		pid="$launcher_pid"
		break
	fi
	candidate="$(pgrep -n -f -- "$module" 2>/dev/null || true)"
	if [[ -n "$candidate" ]] && is_gui_pid "$candidate"; then
		pid="$candidate"
		break
	fi
	sleep 0.1
done

if [[ -z "$pid" ]]; then
	echo "GUI process did not start; log:" >&2
	tail -n 40 -- "$log" >&2 || true
	exit 1
fi
printf '%s\n' "$pid" >"$pidfile"

if wait_for_window; then
	echo "pcb-sender GUI running: pid=$pid display=$display log=$log"
	exit 0
fi

echo "GUI pid=$pid started but no window within ${start_timeout}s; log:" >&2
tail -n 40 -- "$log" >&2 || true
exit 1
