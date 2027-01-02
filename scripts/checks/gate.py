from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

IN_SCOPE_ROOTS = ("harness/", "lib/", "scripts/", "tests/", "tools/")
IN_SCOPE_FILES = frozenset({"pyproject.toml", "uv.lock", "opencode.json"})
PLAN_PREFIX = "docs/plans/"
ISSUE_PREFIX = "docs/issues/"
PYTHON_SUFFIXES = (".py", ".pyi")
SHELL_SUFFIXES = (".sh", ".bash")
DATA_SUFFIXES = (".yaml", ".yml", ".json")
TEST_ROOT = "tests/"
TEST_PREFIX = "test_"


@dataclass(frozen=True)
class Layout:
    python: tuple[str, ...]
    shell: tuple[str, ...]
    harness: tuple[str, ...]
    harness_python: tuple[str, ...]
    tools_python: tuple[str, ...]
    data: tuple[str, ...]

    @property
    def layered_python(self) -> tuple[str, ...]:
        return (*self.harness_python, *self.tools_python)


def _run(argv: list[str], root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603  # ARCH-006: explicit argv list, shell=False
        argv,
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )


def _which(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        sys.stderr.write(
            f"FAIL: required tool '{name}' is missing; "
            "run scripts/provision/dev_pc/toolchain.sh verify\n"
        )
        raise SystemExit(1)
    return path


def _venv_tool(name: str) -> str:
    path = Path(sys.executable).parent / name
    if not path.is_file():
        sys.stderr.write(
            f"FAIL: dev environment is incomplete ('{path}'); "
            "run scripts/provision/dev_pc/toolchain.sh dev\n"
        )
        raise SystemExit(1)
    return str(path)


def repo_root() -> Path:
    result = _run([_which("git"), "rev-parse", "--show-toplevel"], Path.cwd())
    if result.returncode != 0:
        sys.stderr.write("FAIL: not a git repository\n")
        raise SystemExit(1)
    return Path(result.stdout.strip())


def _git_paths(git: str, root: Path, args: list[str]) -> list[str]:
    result = _run([git, *args], root)
    if result.returncode != 0:
        sys.stderr.write(f"FAIL: git {' '.join(args)} failed\n")
        raise SystemExit(1)
    return [item for item in result.stdout.split("\0") if item]


def in_scope(path: str) -> bool:
    return path.startswith(IN_SCOPE_ROOTS) or path in IN_SCOPE_FILES


def is_plan(path: str) -> bool:
    return path.startswith(PLAN_PREFIX) and path.endswith(".md")


def is_issue(path: str) -> bool:
    return path.startswith(ISSUE_PREFIX) and path.endswith(".md")


def is_python(path: str) -> bool:
    return path.endswith(PYTHON_SUFFIXES)


def is_shell(path: str) -> bool:
    return path.startswith("scripts/git-hooks/") or path.endswith(SHELL_SUFFIXES)


def is_data(path: str) -> bool:
    return path.endswith(DATA_SUFFIXES)


def classify(files: list[str]) -> Layout:
    python: list[str] = []
    shell: list[str] = []
    harness: list[str] = []
    harness_python: list[str] = []
    tools_python: list[str] = []
    data: list[str] = []
    for name in files:
        if is_python(name):
            python.append(name)
        if is_shell(name):
            shell.append(name)
        if is_data(name):
            data.append(name)
        if name.startswith(("harness/", "lib/")):
            harness.append(name)
        if name.startswith("harness/") and is_python(name):
            harness_python.append(name)
        if name.startswith("tools/") and is_python(name):
            tools_python.append(name)
    return Layout(
        python=tuple(python),
        shell=tuple(shell),
        harness=tuple(harness),
        harness_python=tuple(harness_python),
        tools_python=tuple(tools_python),
        data=tuple(data),
    )


def _module_path(path: str) -> str | None:
    """Return the importable module name for a staged Python file."""
    if not is_python(path):
        return None
    parts = path[: -len(".py")].split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts) or None


def _is_test_file(path: str) -> bool:
    return path.startswith(TEST_ROOT) and Path(path).name.startswith(TEST_PREFIX)


def targeted_tests(files: list[str], root: Path) -> list[str]:
    """Tests implied by the staged set: changed tests plus their importers.

    A staged test file is run directly. A staged module pulls in every test file
    that names its import path. Unrelated tests are left out so the commit gate
    stays within the latency budget; the full suite remains a manual step.
    """
    selected = {name for name in files if _is_test_file(name)}
    modules = [name for name in (_module_path(path) for path in files) if name]
    if not modules:
        return sorted(selected)
    pattern = re.compile("|".join(re.escape(module) + r"(?![A-Za-z0-9_.])" for module in modules))
    for test in sorted(
        path.relative_to(root).as_posix() for path in (root / TEST_ROOT).rglob(f"{TEST_PREFIX}*.py")
    ):
        if test in selected:
            continue
        text = (root / test).read_text(encoding="utf-8")
        if pattern.search(text):
            selected.add(test)
    return sorted(selected)


def _fail_if_partially_staged(files: list[str], dirty: list[str]) -> None:
    dirty_set = set(dirty)
    for name in files:
        if name not in dirty_set:
            continue
        sys.stderr.write(
            f"FAIL: '{name}' is staged but also has unstaged changes; stage or stash first\n"
        )
        raise SystemExit(1)


def _run_check(label: str, argv: list[str], root: Path) -> None:
    result = _run(argv, root)
    if result.returncode == 0:
        return
    for text in (result.stdout, result.stderr):
        if not text:
            continue
        sys.stderr.write(text)
        if not text.endswith("\n"):
            sys.stderr.write("\n")
    sys.stderr.write(f"FAIL: {label}\n")
    raise SystemExit(1)


def _parse_mode(argv: Sequence[str] | None) -> bool:
    parser = argparse.ArgumentParser(description="Harness commit gate: PASS or FAIL only")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--staged",
        action="store_true",
        help="check the staged set (default)",
    )
    mode.add_argument(
        "--all",
        action="store_true",
        help="check every tracked in-scope file instead of the staged set",
    )
    args = parser.parse_args(argv)
    return cast(bool, args.all)


def _collect_files(check_all: bool, root: Path) -> tuple[list[str], list[str]]:
    git = _which("git")
    if check_all:
        tracked = _git_paths(git, root, ["ls-files", "-z"])
        untracked = _git_paths(
            git,
            root,
            ["ls-files", "--others", "--exclude-standard", "-z"],
        )
        return sorted(set(tracked) | set(untracked)), []
    all_files = _git_paths(
        git,
        root,
        ["diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"],
    )
    dirty = _git_paths(git, root, ["diff", "--name-only", "-z"])
    return all_files, dirty


def _pyright_include_roots(root: Path) -> tuple[str, ...]:
    config = root / "pyproject.toml"
    if not config.is_file():
        return ()
    data = cast(dict[str, object], tomllib.loads(config.read_text(encoding="utf-8")))
    tool = data.get("tool")
    if not isinstance(tool, dict):
        return ()
    table = cast(dict[str, object], tool).get("pyright")
    if not isinstance(table, dict):
        return ()
    raw = cast(dict[str, object], table).get("include")
    if not isinstance(raw, list):
        return ()
    entries = cast(list[object], raw)
    return tuple(
        item.strip().rstrip("/") for item in entries if isinstance(item, str) and item.strip()
    )


def pyright_targets(python_files: tuple[str, ...], root: Path) -> list[str]:
    """Return the staged Python files pyright's configured include owns."""
    roots = _pyright_include_roots(root)
    return [
        name
        for name in python_files
        if any(name == item or name.startswith(item + "/") for item in roots)
    ]


def _run_python_checks(layout: Layout, root: Path, *, check_all: bool = False) -> None:
    if not layout.python:
        return
    ruff = _venv_tool("ruff")
    _run_check("STY-001", [ruff, "format", "--check", *layout.python], root)
    _run_check("STY-002", [ruff, "check", *layout.python], root)
    if check_all:
        _run_check("STY-003", [_venv_tool("pyright")], root)
        dead_code = [sys.executable, "-m", "scripts.checks.dead_code", "--root", str(root)]
    else:
        targets = pyright_targets(layout.python, root)
        if targets:
            _run_check("STY-003", [_venv_tool("pyright"), *targets], root)
        dead_code = [
            sys.executable,
            "-m",
            "scripts.checks.dead_code",
            "--root",
            str(root),
            *layout.python,
        ]
    _run_check("STY-009", dead_code, root)


def _run_shell_checks(layout: Layout, root: Path) -> None:
    if not layout.shell:
        return
    shfmt = _which("shfmt")
    shellcheck = _which("shellcheck")
    _run_check("STY-004", [shfmt, "-d", "-ln", "bash", *layout.shell], root)
    _run_check("STY-005", [shellcheck, *layout.shell], root)


def _run_architecture_checks(layout: Layout, files: list[str], root: Path) -> None:
    python = sys.executable
    if layout.harness:
        _run_check(
            "ARCH-001",
            [
                python,
                "-m",
                "scripts.checks.arch_001",
                "--boards-root",
                "boards",
                *layout.harness,
            ],
            root,
        )
    comment_files = (*layout.python, *layout.shell)
    if comment_files:
        _run_check(
            "CMT-001/CMT-002",
            [python, "-m", "scripts.checks.comments", *comment_files],
            root,
        )
    if layout.layered_python:
        _run_check(
            "ARCH-004",
            [python, "-m", "scripts.checks.import_layers", *layout.layered_python],
            root,
        )
    if files:
        _run_check("STY-006", [python, "-m", "scripts.checks.paths", *files], root)
    if layout.data:
        _run_check(
            "CFG-001/CFG-002",
            [
                python,
                "-m",
                "scripts.checks.configs",
                *layout.data,
            ],
            root,
        )
    if files:
        _run_check(
            "ARCH-002",
            [
                python,
                "-m",
                "scripts.checks.generated",
                "--repo-root",
                str(root),
                *files,
            ],
            root,
        )
    if layout.shell:
        _run_check(
            "ARCH-006",
            [python, "-m", "scripts.checks.shell_wrappers", *layout.shell],
            root,
        )


def _run_reference_checks(files: list[str], root: Path) -> None:
    targets = [name for name in files if name.endswith(".md")]
    if not targets:
        return
    _run_check(
        "REF-001",
        [
            sys.executable,
            "-m",
            "scripts.checks.references",
            "--root",
            str(root),
            *targets,
        ],
        root,
    )


def _run_skill_checks(files: list[str], root: Path) -> None:
    targets = [name for name in files if name.startswith(".opencode/skills/")]
    if not targets:
        return
    _run_check(
        "SKL-001",
        [sys.executable, "-m", "scripts.checks.skills", "--root", str(root), *targets],
        root,
    )


def _run_feed_checks(files: list[str], root: Path) -> None:
    if not files:
        return
    _run_check("PROC-001", [sys.executable, "-m", "scripts.checks.feeds", *files], root)


def _run_timeout_checks(python_files: tuple[str, ...], root: Path) -> None:
    targets = [
        name
        for name in python_files
        if name.startswith("tools/cnc_sender/") and name.endswith(".py")
    ]
    if not targets:
        return
    _run_check("PROC-002", [sys.executable, "-m", "scripts.checks.timeouts", *targets], root)


def _run_symbol_checks(files: list[str], root: Path) -> None:
    if not files:
        return
    _run_check(
        "DSG-001",
        [sys.executable, "-m", "scripts.checks.symbols", "--repo-root", str(root), *files],
        root,
    )


CIRCUIT_INPUT_PREFIXES = (
    "board.yaml",
    "bom/",
    "design/circuit.yaml",
    "design/placement.yaml",
    "design/schematic_layout.yaml",
    "design/schematic.kicad_sch",
)


def _board_has_circuit_inputs(board_rel: str, files: list[str]) -> bool:
    for name in files:
        if name.startswith("lib/components/"):
            return True
        if not name.startswith(board_rel + "/"):
            continue
        relative = name[len(board_rel) + 1 :]
        if any(
            relative == prefix or (prefix.endswith("/") and relative.startswith(prefix))
            for prefix in CIRCUIT_INPUT_PREFIXES
        ):
            return True
        if relative.startswith("design/") and relative.endswith(".kicad_sym"):
            return True
    return False


def _has_capture_artifacts(board_root: Path) -> bool:
    """True when a board has committed Stage-3 consumers to compare with topology.

    A board may commit ``design/circuit.yaml`` before schematic capture (for
    example to capture topology during intake); without any committed
    schematic/netlist/BOM/placement consumer there is nothing for CIRCUIT-001
    to prove yet. A captured board that lost its schematic still carries one of
    the other artifacts and stays fail-closed in ``check_circuit``.
    """
    return any(
        (board_root / name).is_file()
        for name in (
            "design/schematic.kicad_sch",
            "design/netlist.net",
            "design/schematic.svg",
            "design/schematic.json",
            "design/schematic_layout.yaml",
            "design/placement.yaml",
            "bom/selected.csv",
        )
    )


def _run_circuit_checks(all_files: list[str], root: Path, check_all: bool) -> None:
    from harness.stages.circuit_check import CircuitCheckError, check_circuit

    boards_root = root / "boards"
    if not boards_root.is_dir():
        return
    for circuit in sorted(boards_root.glob("*/design/circuit.yaml")):
        board_root = circuit.parents[1]
        board_rel = board_root.relative_to(root).as_posix()
        if not check_all and not _board_has_circuit_inputs(board_rel, all_files):
            continue
        if not _has_capture_artifacts(board_root):
            continue
        try:
            check_circuit(root, board_root)
        except CircuitCheckError as exc:
            sys.stderr.write(str(exc) + "\n")
            sys.stderr.write("FAIL: CIRCUIT-001\n")
            raise SystemExit(1) from None


def _run_external_config_checks(files: list[str], root: Path) -> None:
    if "opencode.json" in files:
        _run_check("CFG-003", [_which("opencode"), "debug", "config"], root)
        _run_check(
            "CFG-006",
            [
                sys.executable,
                "-m",
                "scripts.checks.opencode_mcp",
                "--root",
                str(root),
                "opencode.json",
            ],
            root,
        )
    if "pyproject.toml" in files or "uv.lock" in files:
        _run_check("CFG-004", [_which("uv"), "lock", "--check"], root)


def _run_plan_checks(plans: list[str], check_all: bool, root: Path) -> None:
    base = [sys.executable, "-m", "scripts.checks.plans", "--root", str(root)]
    if check_all:
        _run_check("PLN-001/PLN-008", base, root)
    elif plans:
        _run_check("PLN-001/PLN-008", [*base, *plans], root)


def _run_issue_checks(issues: list[str], check_all: bool, root: Path) -> None:
    base = [sys.executable, "-m", "scripts.checks.issues", "--root", str(root)]
    if check_all:
        _run_check("ISS-001/ISS-008", base, root)
    elif issues:
        _run_check("ISS-001/ISS-008", [*base, *issues], root)


def main(argv: Sequence[str] | None = None) -> int:
    check_all = _parse_mode(argv)
    root = repo_root()
    all_files, dirty = _collect_files(check_all, root)
    plans = (
        []
        if check_all
        else [name for name in all_files if is_plan(name) and (root / name).is_file()]
    )
    issues = (
        []
        if check_all
        else [name for name in all_files if is_issue(name) and (root / name).is_file()]
    )
    if not check_all:
        _fail_if_partially_staged(plans, dirty)
        _fail_if_partially_staged(issues, dirty)
    _run_plan_checks(plans, check_all, root)
    _run_issue_checks(issues, check_all, root)
    files = [name for name in all_files if in_scope(name) and (root / name).is_file()]
    if not check_all:
        _fail_if_partially_staged(files, dirty)
    layout = classify(files)
    _run_python_checks(layout, root, check_all=check_all)
    _run_shell_checks(layout, root)
    _run_architecture_checks(layout, files, root)
    _run_timeout_checks(layout.python, root)
    _run_reference_checks(all_files, root)
    _run_skill_checks(all_files, root)
    _run_feed_checks(all_files, root)
    board_schematics = [
        name
        for name in all_files
        if name.startswith("boards/")
        and name.endswith("/design/schematic.kicad_sch")
        and (root / name).is_file()
    ]
    _run_symbol_checks(board_schematics, root)
    _run_external_config_checks(files, root)
    _run_circuit_checks(all_files, root, check_all)
    tests = ["tests/checks"] if check_all else targeted_tests(files, root)
    if tests:
        _run_check("DRIFT-004", [_venv_tool("pytest"), "-q", *tests], root)
    sys.stdout.write("PASS: commit gate\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
