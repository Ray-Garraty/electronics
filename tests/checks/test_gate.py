from __future__ import annotations

from pathlib import Path

import pytest

from scripts.checks import gate
from scripts.checks.gate import (
    _board_has_circuit_inputs,
    classify,
    in_scope,
    is_issue,
    is_plan,
    is_shell,
    pyright_targets,
    targeted_tests,
)


def test_scope() -> None:
    assert in_scope("harness/x.py")
    assert in_scope("scripts/checks/run.sh")
    assert in_scope("tools/cnc_sender/events.py")
    assert in_scope("pyproject.toml")
    assert not in_scope("README.md")
    assert not in_scope("boards/ph_orp/board.yaml")


def test_shell_detection() -> None:
    assert is_shell("scripts/git-hooks/pre-commit")
    assert is_shell("scripts/provision/dev_pc/toolchain.sh")


def test_plan_detection() -> None:
    assert is_plan("docs/plans/024_sample.md")
    assert is_plan("docs/plans/archive/024_sample.md")
    assert not is_plan("docs/plans/024_sample.txt")
    assert not is_plan("docs/specs/schematic_generation.md")


def test_issue_detection() -> None:
    assert is_issue("docs/issues/26_12_20_sample.md")
    assert is_issue("docs/issues/archive/26_12_20_sample.md")
    assert not is_issue("docs/issues/26_12_20_sample.txt")
    assert not is_issue("docs/plans/024_sample.md")


def test_classify() -> None:
    layout = classify(
        [
            "harness/a.py",
            "scripts/checks/run.sh",
            "lib/m.yaml",
            "tools/cnc_sender/events.py",
            "opencode.json",
        ]
    )
    assert layout.python == ("harness/a.py", "tools/cnc_sender/events.py")
    assert layout.shell == ("scripts/checks/run.sh",)
    assert layout.harness == ("harness/a.py", "lib/m.yaml")
    assert layout.harness_python == ("harness/a.py",)
    assert layout.tools_python == ("tools/cnc_sender/events.py",)
    assert layout.layered_python == ("harness/a.py", "tools/cnc_sender/events.py")
    assert layout.data == ("lib/m.yaml", "opencode.json")


def _tree(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def test_targeted_tests_runs_staged_test(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "tests/harness/test_one.py": "",
            "tests/harness/test_two.py": "",
        },
    )
    assert targeted_tests(["tests/harness/test_one.py"], tmp_path) == ["tests/harness/test_one.py"]


def test_targeted_tests_pulls_importers(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "tests/harness/test_one.py": "from harness.gates.alpha import run\n",
            "tests/harness/test_two.py": "from harness.gates.beta import run\n",
            "tests/harness/test_unrelated.py": "from harness.gates.alpha2 import run\n",
        },
    )
    assert targeted_tests(["harness/gates/alpha.py"], tmp_path) == ["tests/harness/test_one.py"]


def test_targeted_tests_includes_support_importers(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "tests/support/helper.py": "",
            "tests/harness/test_one.py": "from tests.support.helper import thing\n",
        },
    )
    assert targeted_tests(["tests/support/helper.py"], tmp_path) == ["tests/harness/test_one.py"]


def test_targeted_tests_ignores_non_python(tmp_path: Path) -> None:
    _tree(tmp_path, {"tests/harness/test_one.py": ""})
    assert targeted_tests(["lib/machine/m.yaml", "pyproject.toml"], tmp_path) == []


def test_circuit_inputs_trigger_a_board_check() -> None:
    board = "boards/b1"
    assert _board_has_circuit_inputs(board, [f"{board}/design/circuit.yaml"])
    assert _board_has_circuit_inputs(board, [f"{board}/design/placement.yaml"])
    assert _board_has_circuit_inputs(board, [f"{board}/bom/selected.csv"])
    assert _board_has_circuit_inputs(board, ["lib/components/x/x.yaml"])
    assert not _board_has_circuit_inputs(board, [f"{board}/spec/ts.md"])
    assert not _board_has_circuit_inputs(board, ["boards/b2/design/circuit.yaml"])


def test_pyright_targets_follow_configured_include(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            "pyproject.toml": '[tool.pyright]\ninclude = ["harness", "scripts", "tools"]\n',
        },
    )
    files = (
        "harness/a.py",
        "scripts/checks/b.py",
        "tools/c.py",
        "tests/checks/test_x.py",
        "lib/m.yaml",
    )
    assert pyright_targets(files, tmp_path) == [
        "harness/a.py",
        "scripts/checks/b.py",
        "tools/c.py",
    ]
    assert pyright_targets(("harness/a.py",), tmp_path / "missing") == []


def test_opencode_config_runs_mcp_command_path_check(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[tuple[str, list[str]]] = []
    monkeypatch.setattr(gate, "_which", lambda name: name)
    monkeypatch.setattr(
        gate,
        "_run_check",
        lambda label, argv, root: calls.append((label, argv)),
    )
    gate._run_external_config_checks(["opencode.json"], tmp_path)
    by_label = dict(calls)
    assert by_label["CFG-003"] == ["opencode", "debug", "config"]
    assert "scripts.checks.opencode_mcp" in by_label["CFG-006"]
    assert by_label["CFG-006"][-1] == "opencode.json"
    calls.clear()
    gate._run_external_config_checks(["harness/a.py"], tmp_path)
    assert calls == []


def test_python_checks_use_only_staged_targets(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _tree(
        tmp_path,
        {
            "pyproject.toml": '[tool.pyright]\ninclude = ["harness", "scripts", "tools"]\n',
            "harness/a.py": "",
            "tests/checks/test_x.py": "",
        },
    )
    calls: list[tuple[str, list[str]]] = []
    monkeypatch.setattr(
        gate,
        "_run_check",
        lambda label, argv, root: calls.append((label, argv)),
    )
    layout = gate.classify(["harness/a.py", "tests/checks/test_x.py"])
    gate._run_python_checks(layout, tmp_path)
    by_label = dict(calls)
    assert by_label["STY-003"][-1:] == ["harness/a.py"]
    assert "tests/checks/test_x.py" not in by_label["STY-003"]
    assert "harness/a.py" in by_label["STY-009"]
    assert "tests/checks/test_x.py" in by_label["STY-009"]

    calls.clear()
    gate._run_python_checks(layout, tmp_path, check_all=True)
    by_label = dict(calls)
    assert len(by_label["STY-003"]) == 1
    assert "harness/a.py" not in by_label["STY-009"]
    assert "tests/checks/test_x.py" not in by_label["STY-009"]
