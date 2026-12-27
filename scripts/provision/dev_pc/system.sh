#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════
#  system.sh — dev-PC SYSTEM dependency provisioning (SUDO / root only).
#
#  Installs everything that needs the package manager or root-owned paths
#  for the AI-agent PCB prototyping pipeline (see README.md §5):
#    - EDA:        KiCad 9.0 (kicad-cli, pcbnew python module) + ngspice
#    - Java:       headless JRE 17+ (Freerouting jar runs on it)
#    - Build deps: pcb2gcode (not packaged) is built in toolchain.sh; this
#                  script installs its -dev dependencies.
#    - Tooling:    python3/pip/venv, pipx, jq, git/make/cmake, curl/unzip
#    - KiCad 9 on Ubuntu/Mint comes from ppa:kicad/kicad-9.0-releases
#      (distro repos ship 7.x on noble). The PPA is added only when the
#      installed/missing kicad-cli is older than 9.
#
#  Run ONLY via sudo — the OPERATOR runs this one. The user-space half is
#  scripts/provision/dev_pc/toolchain.sh (no sudo, agent- or operator-run)
#  and MUST run AFTER this script.
#
#  Usage: sudo scripts/provision/dev_pc/system.sh
#  Then:  bash scripts/provision/dev_pc/toolchain.sh all
# ═══════════════════════════════════════════════════════════════════
set -euo pipefail

die() {
	echo "ERROR: $*" >&2
	exit 1
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
	sed -n '2,24p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
	exit 0
fi

if [[ "${EUID}" -ne 0 ]]; then
	echo "ERROR: this is the SUDO provisioning script — it installs SYSTEM packages" >&2
	echo "       (apt/dnf/pacman) and must be run as root:  sudo ${0}" >&2
	echo "       The non-privileged toolchain build is a SEPARATE script:" >&2
	echo "       bash scripts/provision/dev_pc/toolchain.sh all" >&2
	exit 1
fi

# ── package sets per package manager ───────────────────────────────
# apt names are verified against Ubuntu noble / Mint 22.3. dnf/pacman are
# best-effort equivalents; on those distros KiCad 9 availability depends on
# the distro and the post-install version gate below will say so.
APT_PKGS=(
	build-essential cmake pkg-config git curl wget unzip ca-certificates
	python3 python3-pip python3-venv python3-dev pipx
	jq make shellcheck
	default-jre-headless
	ngspice
	software-properties-common
	kicad
	# pcb2gcode build dependencies (built in toolchain.sh)
	libboost-program-options-dev libboost-filesystem-dev libboost-system-dev
	libboost-test-dev libgtkmm-2.4-dev libglibmm-2.4-dev
	gerbv librsvg2-dev libgeos++-dev
	# Qt xcb platform plugin (pcb-sender GUI)
	libxcb-cursor0
)
DNF_PKGS=(
	gcc gcc-c++ make cmake pkgconf-pkg-config git curl wget unzip
	python3 python3-pip python3-virtualenv python3-devel pipx
	jq ShellCheck
	java-21-openjdk-headless
	ngspice
	kicad
	boost-devel gtkmm24-devel glibmm24-devel
	gerbv-devel librsvg2-devel geos-devel
	xcb-util-cursor
)
PACMAN_PKGS=(
	base-devel cmake pkgconf git curl wget unzip
	python python-pip python-virtualenv python-pipx
	jq shellcheck
	jre-openjdk-headless
	ngspice
	kicad
	boost gtkmm2 glibmm
	gerbv librsvg geos
	xcb-util-cursor
)

kicad_major() {
	local v
	v="$(kicad-cli --version 2>/dev/null || true)"
	[[ -n "$v" ]] || {
		echo 0
		return
	}
	printf '%s\n' "$v" | grep -oE '[0-9]+' | head -n1 || true
}

# ── package manager detection ──────────────────────────────────────
if command -v apt-get >/dev/null 2>&1; then
	PM=apt
elif command -v dnf >/dev/null 2>&1; then
	PM=dnf
elif command -v pacman >/dev/null 2>&1; then
	PM=pacman
else
	die "no supported package manager found (apt/dnf/pacman)"
fi
echo "==> package manager: ${PM}"

# ── install ────────────────────────────────────────────────────────
case "$PM" in
apt)
	apt-get update
	# KiCad 9 PPA (Ubuntu/Debian derivatives only). Distro repos on noble
	# ship 7.x, which fails the §5 min-version gate.
	if [[ "$(kicad_major)" -lt 9 ]]; then
		if [[ -n "${UBUNTU_CODENAME:-}" ]] || grep -qi 'ubuntu' /etc/os-release 2>/dev/null; then
			command -v add-apt-repository >/dev/null 2>&1 ||
				apt-get install -y software-properties-common
			echo "==> adding ppa:kicad/kicad-9.0-releases (installed kicad < 9)"
			add-apt-repository -y ppa:kicad/kicad-9.0-releases
			apt-get update
		else
			echo "WARNING: this is not an Ubuntu derivative; the KiCad 9 PPA is unavailable." >&2
			echo "         Ensure your distro provides kicad >= 9.0 or install it manually." >&2
		fi
	fi
	echo "==> installing apt packages..."
	DEBIAN_FRONTEND=noninteractive apt-get install -y "${APT_PKGS[@]}"
	# Ubuntu 24.04 bug: libgerbv.pc has an empty Version field, which breaks
	# the pcb2gcode CMake configure. Patch it once (root-owned file).
	GERBV_PC="$(find /usr/lib -name libgerbv.pc -print -quit 2>/dev/null || true)"
	if [[ -n "$GERBV_PC" ]] && grep -qE '^Version:[[:space:]]*$' "$GERBV_PC"; then
		echo "==> patching empty Version in ${GERBV_PC} (Ubuntu 24.04 workaround)"
		sed -i 's/^Version:[[:space:]]*$/Version: 2.10.0/' "$GERBV_PC"
	fi
	;;
dnf)
	echo "==> installing dnf packages..."
	dnf install -y "${DNF_PKGS[@]}"
	;;
pacman)
	echo "==> installing pacman packages..."
	pacman -Sy --needed --noconfirm "${PACMAN_PKGS[@]}"
	;;
esac

# ── serial port access for the operator user ───────────────────────
# /dev/ttyUSB* (CNC controller) is root:dialout; the GUI opens it as the
# invoking user. Membership only takes effect after a fresh login.
OPERATOR_USER="${SUDO_USER:-}"
if [[ -n "$OPERATOR_USER" && "$OPERATOR_USER" != "root" ]]; then
	if getent group dialout >/dev/null 2>&1; then
		if id -nG "$OPERATOR_USER" | tr ' ' '\n' | grep -qx dialout; then
			echo "==> ${OPERATOR_USER} already in dialout"
		else
			echo "==> adding ${OPERATOR_USER} to dialout (re-login required)"
			usermod -aG dialout "$OPERATOR_USER"
		fi
	fi
fi

# ── verify the system-owned tools ──────────────────────────────────
echo "==> verifying system tools..."
MISSING=()
for tool in kicad-cli ngspice java python3 pipx jq git make cmake g++ pkg-config; do
	if command -v "$tool" >/dev/null 2>&1; then
		# ngspice prints "******" on its first --version line; use the first
		# line that actually carries a digit.
		out="$("$tool" --version 2>&1 || true)"
		line="$(printf '%s\n' "$out" | grep -m1 -E '[0-9]' || true)"
		echo "    ${tool}: ${line:-unknown}"
	else
		echo "    ${tool}: MISSING" >&2
		MISSING+=("$tool")
	fi
done
[[ ${#MISSING[@]} -eq 0 ]] ||
	die "system tools still missing after install: ${MISSING[*]} (check the ${PM} package set)"

KICAD_MAJOR="$(kicad_major)"
[[ "$KICAD_MAJOR" -ge 9 ]] ||
	die "KiCad >= 9.0 required (found '${KICAD_MAJOR}'). Install KiCad 9 manually and re-run."

echo "==> pcb2gcode build deps:"
for pc in libgerbv gtkmm-2.4 glibmm-2.4 librsvg-2.0 geos; do
	if pkg-config --exists "$pc"; then
		echo "    ${pc}: $(pkg-config --modversion "$pc")"
	else
		die "pkg-config '${pc}' missing — install the pcb2gcode -dev deps and re-run"
	fi
done

echo
echo "==> Next step (no sudo): bash scripts/provision/dev_pc/toolchain.sh all"
echo "==> Done."
