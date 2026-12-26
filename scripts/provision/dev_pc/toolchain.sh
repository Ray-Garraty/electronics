#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════
#  toolchain.sh — build ALL dev-PC toolchains in USER-SPACE (no sudo).
#
#  Safe for an AI agent or the operator: every artifact lands under
#  $HOME/.local/ or $HOME/.cache/, nothing asks for sudo and nothing writes
#  under /usr or /etc. SYSTEM packages are owned exclusively by
#  scripts/provision/dev_pc/system.sh — run it FIRST.
#
#  Phases (default: all):
#    dev          materialize the locked Python dev environment (uv sync)
#    pcb2gcode    build the pinned pcb2gcode (native gerber -> gcode, --mcp)
#                 from source into $PREFIX (~/.local). Not packaged on
#                 Ubuntu/Mint, hence the local build.
#    freerouting  download the pinned Freerouting jar + a `freerouting`
#                 wrapper into $PREFIX. The pinned jar needs Java 25; if the
#                 system JRE is older, a user-space Temurin JDK is provisioned
#                 under $PREFIX (no sudo).
#    yq           install Mike Farah's yq into $PREFIX/bin if not on PATH.
#    shfmt        install pinned shfmt into $PREFIX/bin (shell formatting gate).
#    node         install pinned Node ${NODE_VERSION} + npm into $PREFIX (no
#                 sudo) and the pinned copperhead npm package from the registry.
#    avr          install an AVR compiler (PlatformIO atmelavr) and avrdude into
#                 $PREFIX (no sudo); compile a trivial .c to .hex as a smoke test.
#    mcp          uv-install the KiCad MCP bridge (kicad-mcp-pro by default;
#                 override with MCP_PKG=dsh-kicad). Uses an isolated Python
#                 ($MCP_PYTHON, default 3.13) under $PREFIX. Non-critical: a
#                 failure warns, it does not abort.
#    verify       self-check the whole provisioning; writes DEPENDENCY_MATRIX.md
#                 and exits 1 on any critical gap.
#
#  Network: github.com / objects.githubusercontent.com are needed for the
#  pcb2gcode, Freerouting and yq downloads; pypi.org for the MCP bridge and
#  PlatformIO core; api.registry.platformio.org for the AVR compiler/avrdude;
#  nodejs.org and registry.npmjs.org for Node and the copperhead npm build;
#  github.com for the pinned shfmt binary.
#  The KiCad 9 PPA (system.sh) needs the Ubuntu archive.
#
#  Env overrides: PREFIX, PCB2GCODE_PIN, FREEROUTING_PIN, FREEROUTING_JAVA_MAJOR,
#                 AVR_PLATFORM, AVR_AVRDUDE_PKG,
#                 MCP_PKG, MCP_PYTHON, PCB2GCODE_JOBS, PCB2GCODE_CXX_FLAGS_RELEASE,
#                 NODE_VERSION, NODE_SHA256, COPPERHEAD_VERSION,
#                 COPPERHEAD_TARBALL_SHA256
#
#  Provisioning order on a fresh dev PC (two layers):
#    1. sudo scripts/provision/dev_pc/system.sh     system deps (root)
#    2. bash scripts/provision/dev_pc/toolchain.sh  user-space tools
#    3. bash scripts/provision/dev_pc/toolchain.sh verify   (certify)
# ═══════════════════════════════════════════════════════════════════
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"

PREFIX="${PREFIX:-$HOME/.local}"
BIN="$PREFIX/bin"
CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/pcb-provision"
JOBS="${PCB2GCODE_JOBS:-$(nproc 2>/dev/null || echo 2)}"

# Make tools installed by earlier phases/resolves visible even when the
# interactive shell does not yet have ~/.local/bin on PATH.
ORIG_PATH="$PATH"
export PATH="$BIN:$PATH"

PCB2GCODE_PIN="${PCB2GCODE_PIN:-v3.3.0}"
FREEROUTING_PIN="${FREEROUTING_PIN:-v2.6.0}"
FREEROUTING_JAVA_MAJOR="${FREEROUTING_JAVA_MAJOR:-25}"
MCP_PKG="${MCP_PKG:-kicad-mcp-pro}"
MCP_PYTHON="${MCP_PYTHON:-3.13}"
AVR_PLATFORM="${AVR_PLATFORM:-atmelavr@5.3.0}"
AVR_AVRDUDE_PKG="${AVR_AVRDUDE_PKG:-platformio/tool-avrdude@1.80100.0}"
SHFMT_VERSION="v3.12.0"
SHFMT_SHA256_AMD64="d9fbb2a9c33d13f47e7618cf362a914d029d02a6df124064fff04fd688a745ea"
SHFMT_SHA256_ARM64="5f3fe3fa6a9f766e6a182ba79a94bef8afedafc57db0b1ad32b0f67fae971ba4"
NODE_VERSION="${NODE_VERSION:-26.15.1}"
NODE_SHA256="${NODE_SHA256:-382e7f8a496c242fcfa2063d23d7904cb5b0629a6cb059e26548f047511e41ae}"
COPPERHEAD_VERSION="${COPPERHEAD_VERSION:-0.15.1}"
COPPERHEAD_TARBALL_SHA256="${COPPERHEAD_TARBALL_SHA256:-6c77aac8db582ee56e700861604fc82e75d01ce84e056e71cfd57b5feb2c9632}"
PIO_HOME="${PLATFORMIO_CORE_DIR:-$HOME/.platformio}"

PCB_SRC="$CACHE/pcb2gcode-src"
PCB_BUILD="$CACHE/pcb2gcode-build"
FR_DIR="$PREFIX/share/freerouting"
FR_JAR="$FR_DIR/freerouting.jar"
JDK_DIR="$PREFIX/share/temurin-${FREEROUTING_JAVA_MAJOR}"
NODE_DIR="$PREFIX/share/node-v${NODE_VERSION}"
COPPERHEAD_HOME="$PREFIX/share/copperhead"
FR_JAVA=""
UV=""
PIO=""

die() {
	echo "ERROR: $*" >&2
	exit 1
}

die_usage() {
	echo "ERROR: $*" >&2
	exit 2
}

need() {
	command -v "$1" >/dev/null 2>&1 || die "missing tool: $1 — run FIRST (needs sudo): sudo scripts/provision/dev_pc/system.sh"
}

if [[ "${EUID}" -eq 0 ]]; then
	die "do NOT run this as root — it is the user-space half; run it as the operator/agent user"
fi
[ -n "${HOME:-}" ] || die "HOME unset"

# Single source of truth for the mode vocabulary.
MODES=(dev pcb2gcode freerouting yq shfmt node avr mcp verify all)
DO_MCP=1

usage() {
	cat <<EOF
Usage:
  toolchain.sh [MODE ...] [--skip-mcp] [-h|--help]

Modes (default: all):
  dev          materialize the locked Python dev environment (.venv) via uv
  pcb2gcode    build pcb2gcode ${PCB2GCODE_PIN} into ${PREFIX}
  freerouting  download Freerouting ${FREEROUTING_PIN} jar + wrapper into ${PREFIX}
  yq           install Mike Farah's yq into ${BIN} (skipped if already on PATH)
  shfmt        install pinned shfmt ${SHFMT_VERSION} into ${BIN}
  node         install pinned Node ${NODE_VERSION} and copperhead npm ${COPPERHEAD_VERSION} into ${PREFIX}
  avr          install PlatformIO ${AVR_PLATFORM} AVR compiler + avrdude into ${PREFIX}
  mcp          uv install ${MCP_PKG} on Python ${MCP_PYTHON} (non-critical; warns on failure)
  verify       self-check provisioning, write DEPENDENCY_MATRIX.md
  all          dev + pcb2gcode + freerouting + yq + shfmt + node + avr + mcp + verify

Flags:
  --skip-mcp   do not install the MCP bridge
  -h, --help   this help

Env overrides: PREFIX, PCB2GCODE_PIN, FREEROUTING_PIN, FREEROUTING_JAVA_MAJOR,
               AVR_PLATFORM, AVR_AVRDUDE_PKG,
               MCP_PKG, MCP_PYTHON, PCB2GCODE_JOBS, PCB2GCODE_CXX_FLAGS_RELEASE,
               NODE_VERSION, NODE_SHA256, COPPERHEAD_VERSION,
               COPPERHEAD_TARBALL_SHA256
Exit status: 0 on completion, 1 on a failed phase, 2 on a bad invocation.
EOF
	exit 0
}

# ver_ge A B -> true when A >= B (sort -V).
ver_ge() {
	[ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | head -n1)" = "$2" ]
}

first_version() {
	printf '%s\n' "$1" | grep -oE '[0-9]+(\.[0-9]+)*' | head -n1 || true
}

java_major() {
	local v
	v="$(java -version 2>&1 | sed -n 's/.*version "\([0-9.]*\)".*/\1/p' | head -n1)"
	[[ -n "$v" ]] || {
		echo 0
		return
	}
	# Legacy "1.8.0_x" scheme.
	if [[ "$v" == 1.* ]]; then
		printf '%s\n' "$v" | cut -d. -f2
	else
		printf '%s\n' "$v" | cut -d. -f1
	fi
}

adoptium_arch() {
	case "$(uname -m)" in
	x86_64 | amd64) echo x64 ;;
	aarch64 | arm64) echo aarch64 ;;
	*) die "unsupported arch for Temurin JDK: $(uname -m)" ;;
	esac
}

ensure_freerouting_java() {
	local required="$1"
	local system_major
	system_major="$(java_major)"
	if ver_ge "${system_major:-0}" "$required"; then
		FR_JAVA="$(command -v java)"
		return 0
	fi
	if [ -x "$JDK_DIR/bin/java" ]; then
		FR_JAVA="$JDK_DIR/bin/java"
		return 0
	fi
	need curl
	local arch tarball url
	arch="$(adoptium_arch)"
	url="https://api.adoptium.net/v3/binary/latest/${required}/ga/linux/${arch}/jdk/hotspot/normal/eclipse"
	tarball="$CACHE/temurin-${required}.tar.gz"
	mkdir -p "$CACHE" "$JDK_DIR"
	echo "== system Java ${system_major} < ${required}; provisioning Temurin ${required} under ${JDK_DIR}"
	curl -sSfL --max-time 600 "$url" -o "$tarball" ||
		die "Temurin ${required} download failed (${url})"
	tar -xzf "$tarball" -C "$JDK_DIR" --strip-components=1 ||
		die "Temurin ${required} archive could not be extracted"
	[ -x "$JDK_DIR/bin/java" ] || die "Temurin ${required} has no bin/java"
	FR_JAVA="$JDK_DIR/bin/java"
}

# ── pcb2gcode ──────────────────────────────────────────────────────
cmd_pcb2gcode() {
	echo "==== pcb2gcode ${PCB2GCODE_PIN} (user-space build) ===="
	if [ -x "$BIN/pcb2gcode" ]; then
		echo "== already present: $BIN/pcb2gcode ($("$BIN/pcb2gcode" --version 2>/dev/null | head -n1))"
		return 0
	fi
	for tool in git cmake make g++ pkg-config; do need "$tool"; done
	pkg-config --exists libgerbv ||
		die "pkg-config 'libgerbv' missing — run FIRST (needs sudo): sudo scripts/provision/dev_pc/system.sh"

	mkdir -p "$CACHE" "$BIN"
	if [ ! -d "$PCB_SRC/.git" ]; then
		echo "== cloning pcb2gcode @ ${PCB2GCODE_PIN} ..."
		git clone --depth 1 --branch "$PCB2GCODE_PIN" \
			https://github.com/pcb2gcode/pcb2gcode.git "$PCB_SRC"
	fi
	local have
	have="$(git -C "$PCB_SRC" describe --tags --exact-match 2>/dev/null || true)"
	[ "$have" = "$PCB2GCODE_PIN" ] ||
		die "pcb2gcode checkout is at '${have:-<unknown>}', expected ${PCB2GCODE_PIN} (remove $PCB_SRC and re-run)"

	echo "== configuring + building pcb2gcode (${JOBS} jobs)..."
	rm -rf "$PCB_BUILD"
	# -O2 instead of Release's default -O3: GCC 13.3 on Ubuntu 24.04 / Mint 22
	# ICEs (segfault in boost/chrono) compiling geos_helpers.cpp at -O3.
	cmake -S "$PCB_SRC" -B "$PCB_BUILD" \
		-DCMAKE_BUILD_TYPE=Release \
		-DCMAKE_CXX_FLAGS_RELEASE="${PCB2GCODE_CXX_FLAGS_RELEASE:--O2 -DNDEBUG}" \
		-DCMAKE_INSTALL_PREFIX="$PREFIX" \
		-DBUILD_TESTING=OFF \
		-DPCB2GCODE_COMPILE_WARNING_AS_ERROR=OFF
	cmake --build "$PCB_BUILD" --parallel "$JOBS"
	cmake --install "$PCB_BUILD"

	[ -x "$BIN/pcb2gcode" ] || die "build finished but $BIN/pcb2gcode is absent"
	"$BIN/pcb2gcode" --help 2>&1 | grep -q -- '--mcp' ||
		echo "WARNING: this pcb2gcode does not advertise --mcp (version pin too old?)" >&2
	echo "OK: pcb2gcode @ $BIN/pcb2gcode"
}

# ── Freerouting ────────────────────────────────────────────────────
cmd_freerouting() {
	echo "==== Freerouting ${FREEROUTING_PIN} (user-space) ===="
	need java

	if [ -s "$FR_JAR" ]; then
		echo "== already present: $FR_JAR"
	else
		local ver="${FREEROUTING_PIN#v}"
		local url="https://github.com/freerouting/freerouting/releases/download/${FREEROUTING_PIN}/freerouting-${ver}.jar"
		mkdir -p "$FR_DIR"
		echo "== downloading ${url}"
		curl -sSfL --max-time 300 "$url" -o "$FR_JAR" ||
			die "Freerouting download failed (${url})"
		[ -s "$FR_JAR" ] || die "downloaded Freerouting jar is empty"
	fi

	ensure_freerouting_java "$FREEROUTING_JAVA_MAJOR"

	mkdir -p "$BIN"
	cat >"$BIN/freerouting" <<EOF
#!/usr/bin/env bash
exec "$FR_JAVA" -jar "$FR_JAR" "\$@"
EOF
	chmod +x "$BIN/freerouting"
	"$FR_JAVA" -version >/dev/null 2>&1 ||
		die "provisioned Freerouting Java is not runnable: $FR_JAVA"
	echo "OK: freerouting wrapper @ $BIN/freerouting (jar $FR_JAR, Java $FR_JAVA)"
}

# ── yq (Mike Farah) ────────────────────────────────────────────────
cmd_yq() {
	echo "==== yq (user-space) ===="
	if command -v yq >/dev/null 2>&1; then
		echo "== already present: $(command -v yq) ($(yq --version 2>&1 | head -n1))"
		return 0
	fi
	need curl
	local arch
	case "$(uname -m)" in
	x86_64 | amd64) arch=amd64 ;;
	aarch64 | arm64) arch=arm64 ;;
	*) die "unsupported arch for yq: $(uname -m)" ;;
	esac
	mkdir -p "$BIN"
	echo "== downloading yq_linux_${arch} ..."
	curl -sSfL --max-time 120 \
		"https://github.com/mikefarah/yq/releases/latest/download/yq_linux_${arch}" \
		-o "$BIN/yq"
	chmod +x "$BIN/yq"
	"$BIN/yq" --version >/dev/null 2>&1 || die "yq binary not runnable"
	echo "OK: yq @ $BIN/yq ($("$BIN/yq" --version 2>&1 | head -n1))"
}

# ── shfmt (shell formatting gate) ──────────────────────────────────
cmd_shfmt() {
	echo "==== shfmt ${SHFMT_VERSION} (user-space) ===="
	local arch sha asset url
	case "$(uname -m)" in
	x86_64 | amd64)
		arch=amd64
		sha="$SHFMT_SHA256_AMD64"
		;;
	aarch64 | arm64)
		arch=arm64
		sha="$SHFMT_SHA256_ARM64"
		;;
	*)
		die "unsupported arch for shfmt: $(uname -m)"
		;;
	esac
	asset="shfmt_${SHFMT_VERSION}_linux_${arch}"
	url="https://github.com/mvdan/sh/releases/download/${SHFMT_VERSION}/${asset}"
	if [ -x "$BIN/shfmt" ] && "$BIN/shfmt" --version 2>/dev/null | grep -q "$SHFMT_VERSION"; then
		echo "== already present: $BIN/shfmt ($("$BIN/shfmt" --version 2>/dev/null | head -n1))"
		return 0
	fi
	mkdir -p "$BIN" "$CACHE"
	curl -sSfL --max-time 180 "$url" -o "$CACHE/$asset" ||
		die "shfmt ${SHFMT_VERSION} download failed (${url})"
	echo "${sha}  ${CACHE}/${asset}" | sha256sum -c - ||
		die "shfmt ${SHFMT_VERSION} sha256 mismatch (${CACHE}/${asset})"
	cp "$CACHE/$asset" "$BIN/shfmt"
	chmod +x "$BIN/shfmt"
	"$BIN/shfmt" --version >/dev/null || die "shfmt binary not runnable"
	echo "OK: shfmt @ $BIN/shfmt ($("$BIN/shfmt" --version | head -n1))"
}

# ── Node.js + pinned copperhead ────────────────────────────────────
node_arch() {
	case "$(uname -m)" in
	x86_64 | amd64) echo x64 ;;
	*) die "unsupported arch for pinned Node tarball: $(uname -m)" ;;
	esac
}

node_wrapper() {
	local name="$1"
	local target="$NODE_DIR/bin/$name"
	[ -x "$target" ] || return 0
	mkdir -p "$BIN"
	cat >"$BIN/$name" <<EOF
#!/usr/bin/env bash
export PATH="$NODE_DIR/bin:\$PATH"
exec "$target" "\$@"
EOF
	chmod +x "$BIN/$name"
}

cmd_node() {
	echo "==== Node ${NODE_VERSION} + copperhead (user-space) ===="
	need curl
	local arch tarball url got
	arch="$(node_arch)"
	tarball="$CACHE/node-v${NODE_VERSION}-linux-${arch}.tar.xz"
	url="https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-${arch}.tar.xz"
	got=""
	if [ -x "$NODE_DIR/bin/node" ]; then
		got="$("$NODE_DIR/bin/node" --version 2>/dev/null || true)"
	fi
	if [ "$got" != "v${NODE_VERSION}" ]; then
		mkdir -p "$CACHE" "$NODE_DIR"
		if [ ! -s "$tarball" ]; then
			echo "== downloading ${url}"
			curl -sSfL --max-time 600 "$url" -o "$tarball" ||
				die "Node ${NODE_VERSION} download failed (${url})"
		fi
		echo "${NODE_SHA256}  ${tarball}" | sha256sum -c - ||
			die "Node ${NODE_VERSION} tarball sha256 mismatch ($tarball)"
		rm -rf "$NODE_DIR"
		mkdir -p "$NODE_DIR"
		tar -xJf "$tarball" -C "$NODE_DIR" --strip-components=1 ||
			die "Node ${NODE_VERSION} archive could not be extracted"
		got="$("$NODE_DIR/bin/node" --version 2>/dev/null || true)"
		[ "$got" = "v${NODE_VERSION}" ] ||
			die "provisioned Node reports '${got:-<none>}', expected v${NODE_VERSION}"
	fi
	local name
	for name in node npm npx; do
		node_wrapper "$name"
	done
	"$BIN/node" --version >/dev/null || die "node wrapper is not runnable: $BIN/node"
	"$BIN/npm" --version >/dev/null || die "npm wrapper is not runnable: $BIN/npm"

	local ch_tarball="$CACHE/copperhead-${COPPERHEAD_VERSION}.tgz"
	local installed=""
	if [ -f "$COPPERHEAD_HOME/node_modules/copperhead/package.json" ]; then
		installed="$("$NODE_DIR/bin/node" -e \
			'process.stdout.write(require(process.argv[1]).version)' \
			"$COPPERHEAD_HOME/node_modules/copperhead/package.json" 2>/dev/null || true)"
	fi
	if [ "$installed" != "$COPPERHEAD_VERSION" ] ||
		[ ! -f "$COPPERHEAD_HOME/node_modules/copperhead/dist/cli.js" ]; then
		mkdir -p "$CACHE" "$COPPERHEAD_HOME"
		if [ ! -s "$ch_tarball" ]; then
			echo "== downloading copperhead@${COPPERHEAD_VERSION} tarball ..."
			curl -sSfL --max-time 600 \
				"https://registry.npmjs.org/copperhead/-/copperhead-${COPPERHEAD_VERSION}.tgz" \
				-o "$ch_tarball" ||
				die "copperhead ${COPPERHEAD_VERSION} download failed"
		fi
		echo "${COPPERHEAD_TARBALL_SHA256}  ${ch_tarball}" | sha256sum -c - ||
			die "copperhead ${COPPERHEAD_VERSION} tarball sha256 mismatch ($ch_tarball)"
		echo "== npm install copperhead@${COPPERHEAD_VERSION} into ${COPPERHEAD_HOME} ..."
		if ! (
			cd "$COPPERHEAD_HOME" || exit 1
			export PATH="$NODE_DIR/bin:$PATH"
			export npm_config_cache="$CACHE/npm"
			"$BIN/npm" install --omit=dev --no-audit --no-fund --no-save --no-package-lock \
				"$ch_tarball"
		); then
			die "copperhead npm install failed in $COPPERHEAD_HOME"
		fi
	fi
	[ -f "$COPPERHEAD_HOME/node_modules/copperhead/dist/cli.js" ] ||
		die "copperhead package did not install dist/cli.js"
	cat >"$BIN/copperhead" <<EOF
#!/usr/bin/env bash
exec "$NODE_DIR/bin/node" "$COPPERHEAD_HOME/node_modules/copperhead/dist/cli.js" "\$@"
EOF
	chmod +x "$BIN/copperhead"
	"$BIN/copperhead" --version >/dev/null || die "copperhead wrapper is not runnable: $BIN/copperhead"
	echo "OK: node $("$BIN/node" --version) @ $BIN/node"
	echo "OK: copperhead ${COPPERHEAD_VERSION} @ $BIN/copperhead"
}

# ── AVR toolchain (PlatformIO atmelavr) ────────────────────────────
# Firmware builds need avr-gcc and avrdude without root. PlatformIO caches the
# compiler and avrdude under $PIO_HOME/packages; thin wrappers in $BIN put them
# on PATH for build scripts and `verify`.
ensure_pio() {
	if command -v pio >/dev/null 2>&1; then
		PIO="$(command -v pio)"
		return 0
	fi
	if [ -x "$BIN/pio" ]; then
		PIO="$BIN/pio"
		return 0
	fi
	ensure_uv
	local tool_dir="$PREFIX/share/uv/tools"
	local -a uvenv=(
		env
		UV_PYTHON_INSTALL_DIR="$PREFIX/share/uv/python"
		UV_TOOL_DIR="$tool_dir"
		UV_TOOL_BIN_DIR="$BIN"
		UV_CACHE_DIR="$CACHE/uv"
	)
	echo "== uv tool install platformio ..."
	"${uvenv[@]}" "$UV" tool install --force platformio ||
		die "PlatformIO install failed (uv tool install platformio)"
	[ -x "$BIN/pio" ] || die "PlatformIO installed but $BIN/pio is absent"
	PIO="$BIN/pio"
}

pio_pkg_bin() {
	local name="$1" hit
	hit="$(find "$PIO_HOME/packages" -type f -name "$name" -perm -u+x -print -quit 2>/dev/null || true)"
	[ -n "$hit" ] || die "PlatformIO binary not found after install: $name (under $PIO_HOME/packages)"
	printf '%s\n' "$hit"
}

avr_wrapper() {
	local name="$1" target="$2"
	mkdir -p "$BIN"
	cat >"$BIN/$name" <<EOF
#!/usr/bin/env bash
exec "$target" "\$@"
EOF
	chmod +x "$BIN/$name"
}

cmd_avr() {
	echo "==== AVR toolchain ${AVR_PLATFORM} (user-space) ===="
	ensure_pio
	export PLATFORMIO_CORE_DIR="$PIO_HOME"

	echo "== installing AVR compiler (${AVR_PLATFORM}) ..."
	"$PIO" pkg install -g -p "$AVR_PLATFORM"
	echo "== installing avrdude (${AVR_AVRDUDE_PKG}) ..."
	"$PIO" pkg install -g -t "$AVR_AVRDUDE_PKG"

	local tcbin target name
	tcbin="$(dirname "$(pio_pkg_bin avr-gcc)")"
	for target in "$tcbin"/avr-*; do
		[ -x "$target" ] || continue
		name="$(basename "$target")"
		avr_wrapper "$name" "$target"
	done
	avr_wrapper avrdude "$(pio_pkg_bin avrdude)"

	local smoke_dir="$CACHE/avr-smoke"
	mkdir -p "$smoke_dir"
	printf 'int main(void) { for (;;) { } }\n' >"$smoke_dir/smoke.c"
	"$BIN/avr-gcc" -mmcu=atmega328p -DF_CPU=16000000UL -Os \
		-o "$smoke_dir/smoke.elf" "$smoke_dir/smoke.c" ||
		die "AVR smoke compile failed (avr-gcc)"
	"$BIN/avr-objcopy" -O ihex -R .eeprom "$smoke_dir/smoke.elf" "$smoke_dir/smoke.hex" ||
		die "AVR smoke convert failed (avr-objcopy)"
	[ -s "$smoke_dir/smoke.hex" ] || die "AVR smoke .hex is empty: $smoke_dir/smoke.hex"

	echo "OK: $BIN/avr-gcc ($("$BIN/avr-gcc" --version 2>&1 | head -n1))"
	echo "OK: $BIN/avrdude ($("$BIN/avrdude" --version 2>&1 | head -n1))"
	echo "OK: AVR smoke hex @ $smoke_dir/smoke.hex"
}

# ── KiCad MCP bridge (non-critical) ────────────────────────────────
# kicad-mcp-pro requires Python >= 3.13; the OS ships 3.12. `uv` manages an
# isolated Python and a tool venv entirely under $PREFIX (no sudo, PEP-668
# clean), so it works on Mint 22.3/Ubuntu 24.04 without deadsnakes.
ensure_uv() {
	if command -v uv >/dev/null 2>&1; then
		UV="$(command -v uv)"
		return 0
	fi
	if [ -x "$BIN/uv" ]; then
		UV="$BIN/uv"
		return 0
	fi
	need curl
	local arch
	case "$(uname -m)" in
	x86_64 | amd64) arch=x86_64-unknown-linux-gnu ;;
	aarch64 | arm64) arch=aarch64-unknown-linux-gnu ;;
	*) die "unsupported arch for uv: $(uname -m)" ;;
	esac
	mkdir -p "$CACHE" "$BIN"
	echo "== downloading uv (${arch}) ..."
	curl -sSfL --max-time 180 \
		"https://github.com/astral-sh/uv/releases/latest/download/uv-${arch}.tar.gz" \
		-o "$CACHE/uv.tar.gz" || die "uv download failed"
	rm -rf "$CACHE/uv-extract"
	mkdir -p "$CACHE/uv-extract"
	tar xzf "$CACHE/uv.tar.gz" -C "$CACHE/uv-extract" || die "uv unpack failed"
	local src
	src="$(find "$CACHE/uv-extract" -type f -name uv -print -quit)"
	[ -n "$src" ] || die "uv binary not found in the release tarball"
	cp "$src" "$BIN/uv"
	chmod +x "$BIN/uv"
	UV="$BIN/uv"
}

cmd_mcp() {
	echo "==== KiCad MCP bridge (${MCP_PKG}, Python ${MCP_PYTHON}) ===="
	ensure_uv
	local tool_dir="$PREFIX/share/uv/tools"
	local -a uvenv=(
		env
		UV_PYTHON_INSTALL_DIR="$PREFIX/share/uv/python"
		UV_TOOL_DIR="$tool_dir"
		UV_TOOL_BIN_DIR="$BIN"
		UV_CACHE_DIR="$CACHE/uv"
	)
	# Repair a tool venv whose base interpreter vanished (e.g. a stale uv
	# interpreter cache entry): the python symlink is dead, reinstall it.
	if [ -e "$tool_dir/$MCP_PKG" ] &&
		! "$tool_dir/$MCP_PKG/bin/python" -c '' >/dev/null 2>&1; then
		echo "== repairing broken tool venv: $tool_dir/$MCP_PKG"
		rm -rf "${tool_dir:?}/$MCP_PKG"
	fi
	# Explicitly provision the interpreter INTO our prefix so the venv never
	# depends on a transient/interactive Python elsewhere.
	echo "== uv python install ${MCP_PYTHON} ..."
	if ! "${uvenv[@]}" "$UV" python install "$MCP_PYTHON"; then
		echo "WARNING: uv python install ${MCP_PYTHON} failed; MCP bridge skipped." >&2
		return 0
	fi
	# `--force` makes this converge even when a stale executable/symlink from a
	# previous (broken) venv is present. uv caches packages, so re-runs are cheap.
	if ! "${uvenv[@]}" "$UV" tool install --force --python "$MCP_PYTHON" "$MCP_PKG"; then
		echo "WARNING: uv tool install '${MCP_PKG}' failed; MCP bridge skipped." >&2
		echo "         Retry later: MCP_PYTHON=${MCP_PYTHON} $0 mcp" >&2
		return 0
	fi
	if command -v "$MCP_PKG" >/dev/null 2>&1; then
		echo "OK: MCP bridge ${MCP_PKG} @ $(command -v "$MCP_PKG")"
	else
		echo "WARNING: ${MCP_PKG} installed but its executable is not on PATH (${BIN})" >&2
	fi
}

# ── dev Python environment (uv, locked) ────────────────────────────
cmd_dev() {
	echo "==== dev Python environment (uv, locked) ===="
	ensure_uv
	[ -f "$REPO_ROOT/pyproject.toml" ] || die "pyproject.toml not found at $REPO_ROOT"
	[ -f "$REPO_ROOT/uv.lock" ] ||
		die "uv.lock not found at $REPO_ROOT — generate it once with: uv lock"
	"${UV}" sync --frozen --group dev
	echo "OK: dev environment at $REPO_ROOT/.venv"
}

# ── verify + DEPENDENCY_MATRIX.md ──────────────────────────────────
cmd_verify() {
	echo "==== verify dev-PC provisioning ===="
	local fail=0
	local matrix
	matrix="$(mktemp)"
	{
		echo "# Dependency Matrix"
		echo
		echo "Generated: $(date -Iseconds)"
		echo
		echo "| Tool | Requirement | Found | Version | Status |"
		echo "|---|---|---|---|---|"
	} >"$matrix"

	row() { # name requirement path version status
		printf '| %s | %s | %s | %s | %s |\n' "$1" "$2" "${3:-—}" "${4:-—}" "$5" >>"$matrix"
	}

	# command check <name> <requirement> <min-version|""> <critical:0|1>
	command_check() {
		local name=$1 req=$2 minv=$3 critical=$4 path ver status
		path="$(command -v "$name" 2>/dev/null || true)"
		if [ -z "$path" ]; then
			row "$name" "$req" "—" "—" "FAIL"
			printf '  FAIL  %-12s not on PATH (%s)\n' "$name" "$req"
			[ "$critical" -eq 1 ] && fail=1
			return
		fi
		# Pick the first --version line that carries a digit: ngspice prints
		# "******" first and only names its version on a later line.
		local raw
		raw="$("$name" --version 2>&1 || true)"
		ver="$(printf '%s\n' "$raw" | grep -m1 -E '[0-9]' || true)"
		[ -n "$ver" ] || ver="$(printf '%s\n' "$raw" | head -n1 || true)"
		status=PASS
		if [ -n "$minv" ]; then
			local n
			n="$(first_version "$ver")"
			if [ -z "$n" ] || ! ver_ge "$n" "$minv"; then
				status="FAIL (<$minv)"
				[ "$critical" -eq 1 ] && fail=1
			fi
		fi
		row "$name" "$req" "$path" "$ver" "$status"
		printf '  %-5s %-12s %s (%s)\n' "${status%% *}" "$name" "$ver" "$path"
	}

	command_check kicad-cli "KiCad >= 9.0" 9 1
	command_check ngspice "ngspice >= 40" 40 1
	command_check python3 "Python >= 3.11" 3.11 1
	command_check java "Java >= 17" 17 1
	command_check pcb2gcode "pcb2gcode (built/cam)" "" 1
	command_check avr-gcc "AVR compiler (avr-gcc)" "" 1
	command_check avrdude "avrdude (AVR flash)" "" 1

	# Pinned Node runtime + copperhead npm package (user-space)
	local node_path node_ver
	node_path="$(command -v node 2>/dev/null || true)"
	node_ver="$(node --version 2>/dev/null || true)"
	if [ -n "$node_path" ] && [ "$node_ver" = "v${NODE_VERSION}" ]; then
		row "node" "Node = v${NODE_VERSION}" "$node_path" "$node_ver" "PASS"
		printf '  PASS  %-12s %s (%s)\n' "node" "$node_ver" "$node_path"
	else
		row "node" "Node = v${NODE_VERSION}" "${node_path:-—}" "${node_ver:-—}" "FAIL"
		printf '  FAIL  %-12s expected v%s, got %s (re-run: toolchain.sh node)\n' \
			"node" "$NODE_VERSION" "${node_ver:-missing}"
		fail=1
	fi
	local copperhead_ver=""
	if [ -f "$COPPERHEAD_HOME/node_modules/copperhead/package.json" ]; then
		copperhead_ver="$("$NODE_DIR/bin/node" -e \
			'process.stdout.write(require(process.argv[1]).version)' \
			"$COPPERHEAD_HOME/node_modules/copperhead/package.json" 2>/dev/null || true)"
	fi
	if [ -x "$BIN/copperhead" ] &&
		[ "$copperhead_ver" = "$COPPERHEAD_VERSION" ] &&
		[ -f "$COPPERHEAD_HOME/node_modules/copperhead/dist/cli.js" ]; then
		row "copperhead" "copperhead CLI (dist/cli.js) ${COPPERHEAD_VERSION}" \
			"$BIN/copperhead" "npm ${copperhead_ver}" "PASS"
		printf '  PASS  %-12s npm %s (%s)\n' "copperhead" "$copperhead_ver" "$BIN/copperhead"
	else
		row "copperhead" "copperhead CLI (dist/cli.js) ${COPPERHEAD_VERSION}" \
			"${BIN}/copperhead" "—" "FAIL"
		printf '  FAIL  %-12s npm %s missing or wrong version (re-run: toolchain.sh node)\n' \
			"copperhead" "$COPPERHEAD_VERSION"
		fail=1
	fi

	# Freerouting is a Java jar behind a wrapper. `-h` prints usage and exits
	# without starting the GUI, so it validates the jar/Java pairing too.
	if [ -x "$BIN/freerouting" ] && [ -s "$FR_JAR" ] && timeout 60 "$BIN/freerouting" -h >/dev/null 2>&1; then
		row "freerouting" "Freerouting >= 1.9" "$BIN/freerouting" "jar ${FREEROUTING_PIN}" "PASS"
		printf '  PASS  %-12s %s\n' "freerouting" "$BIN/freerouting (jar ${FREEROUTING_PIN})"
	elif [ -x "$BIN/freerouting" ] && [ -s "$FR_JAR" ]; then
		row "freerouting" "Freerouting >= 1.9" "$BIN/freerouting" "jar runs?" "FAIL"
		printf '  FAIL  %-12s jar does not run (re-run: toolchain.sh freerouting)\n' "freerouting"
		fail=1
	else
		row "freerouting" "Freerouting >= 1.9" "—" "—" "FAIL"
		printf '  FAIL  %-12s not provisioned\n' "freerouting"
		fail=1
	fi

	command_check yq "yq" "" 1
	command_check shfmt "shfmt (shell format)" "" 1
	command_check jq "jq" "" 1
	command_check git "git" "" 1
	command_check make "make" "" 1
	command_check cmake "cmake" "" 1

	# non-critical: MCP bridge
	if command -v "$MCP_PKG" >/dev/null 2>&1; then
		row "$MCP_PKG" "KiCad MCP bridge" "$(command -v "$MCP_PKG")" "uv tool" "PASS"
		printf '  PASS  %-12s installed via uv\n' "mcp:${MCP_PKG}"
	else
		row "$MCP_PKG" "KiCad MCP bridge" "—" "—" "WARN (optional)"
		printf '  WARN  %-12s not installed (optional)\n' "mcp:${MCP_PKG}"
	fi

	# PATH reachability for user-space bins
	if [[ ":$ORIG_PATH:" != *":$BIN:"* ]]; then
		echo "  NOTE  $BIN is not on PATH — add: export PATH=\"\$HOME/.local/bin:\$PATH\"" >&2
	fi

	cp "$matrix" "$REPO_ROOT/DEPENDENCY_MATRIX.md"
	rm -f "$matrix"
	echo "== wrote $REPO_ROOT/DEPENDENCY_MATRIX.md"

	[ "$fail" -eq 0 ] || {
		echo "ERROR: provisioning has critical gaps (see DEPENDENCY_MATRIX.md)" >&2
		exit 1
	}
	echo "OK: all critical dependencies present."
}

# ── CLI parser + dispatcher ────────────────────────────────────────
parse_args() {
	local arg m match
	for arg in "$@"; do
		case "$arg" in
		--skip-mcp) DO_MCP=0 ;;
		-h | --help) usage ;;
		*)
			match=0
			for m in "${MODES[@]}"; do
				if [ "$arg" = "$m" ]; then
					MODES_SEL+=("$arg")
					match=1
					break
				fi
			done
			[ "$match" -eq 1 ] || die_usage "unknown argument '$arg' (see --help)"
			;;
		esac
	done
}

run_mode() {
	case "$1" in
	dev) cmd_dev ;;
	pcb2gcode) cmd_pcb2gcode ;;
	freerouting) cmd_freerouting ;;
	yq) cmd_yq ;;
	shfmt) cmd_shfmt ;;
	node) cmd_node ;;
	avr) cmd_avr ;;
	mcp)
		if [ "$DO_MCP" -eq 1 ]; then cmd_mcp; else echo "== mcp skipped (--skip-mcp)"; fi
		;;
	verify) cmd_verify ;;
	all)
		cmd_dev
		cmd_pcb2gcode
		cmd_freerouting
		cmd_yq
		cmd_shfmt
		cmd_node
		cmd_avr
		if [ "$DO_MCP" -eq 1 ]; then cmd_mcp; else echo "== mcp skipped (--skip-mcp)"; fi
		cmd_verify
		;;
	*) die "internal: unknown mode '$1'" ;;
	esac
}

MODES_SEL=()
parse_args "$@"
if [ ${#MODES_SEL[@]} -eq 0 ]; then
	MODES_SEL=(all)
fi
for _m in "${MODES_SEL[@]}"; do
	run_mode "$_m"
done
echo "=== provision_toolchain: DONE (${MODES_SEL[*]}) ==="
