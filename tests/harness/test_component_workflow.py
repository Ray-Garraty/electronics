from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import cast

import pytest
import yaml

import harness.stages.component_workflow as component_workflow
from harness.cli.main import main
from harness.gates.bom import BomError
from harness.gates.schematic import SchematicError
from harness.resolve.context import Context, resolve_context
from harness.stages.component_workflow import (
    add_component,
    check_component,
    remove_component,
    replace_component,
    swap_component,
)

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
BOARD = Path("boards") / "synth_board"
CIRCUIT = Path("design") / "circuit.yaml"
SELECTED = Path("bom") / "selected.csv"
LAYOUT = Path("design") / "schematic_layout.yaml"
DECISIONS = Path("spec") / "decisions.md"

_DEFAULT_SELECTED = (
    "ref,variant,rationale\n"
    "U1,synth_opamp,low offset\n"
    "R1,synth_resistor,precision\n"
    "R2,synth_resistor,precision\n"
)
_LAYOUT_WITH_R3 = """date: "2026-12-31"
sheets:
  amp: [U1]
  passive: [R1, R2, R3]
  io: [J9]
"""
_LAYOUT_WITHOUT_R1 = """date: "2026-12-31"
sheets:
  amp: [U1]
  passive: [R2]
  io: [J9]
"""


def _workspace(
    base: Path,
    *,
    local_parts: str = "[J9]",
    selected: str = _DEFAULT_SELECTED,
    layout: str | None = None,
) -> tuple[Path, Path]:
    root = base / "repo"
    shutil.copytree(FIXTURE, root)
    board = root / BOARD
    manifest = board / "board.yaml"
    text = manifest.read_text(encoding="utf-8").replace(
        "local_parts: []", f"local_parts: {local_parts}"
    )
    manifest.write_text(text, encoding="utf-8")
    (board / SELECTED).write_text(selected, encoding="utf-8")
    if layout is not None:
        (board / LAYOUT).write_text(layout, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    return root, board


def _context(root: Path) -> Context:
    return resolve_context(root, "synth_board", {})


def _temp_variant(root: Path, base_id: str, variant_id: str, **overrides: object) -> None:
    base_path = root / "lib" / "components" / base_id / f"{base_id}.yaml"
    document = cast(dict[str, object], yaml.safe_load(base_path.read_text(encoding="utf-8")))
    document["id"] = variant_id
    document.update(overrides)
    path = root / "lib" / "components" / variant_id / f"{variant_id}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    candidates = root / BOARD / "bom" / "candidates.csv"
    lines = candidates.read_text(encoding="utf-8").splitlines()
    for line in lines[1:]:
        fields = line.split(",")
        if len(fields) == 7 and fields[1] == base_id:
            fields[1] = variant_id
            fields[3] = f"SKU_{variant_id.upper()}"
            fields[6] = "test candidate"
            lines.append(",".join(fields))
            break
    candidates.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _snapshot(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _patch_passing_gates(monkeypatch: pytest.MonkeyPatch, calls: list[str]) -> None:
    def gate(name: str) -> object:
        def check(_root: Path, _context: Context) -> object:
            calls.append(name)
            return object()

        return check

    monkeypatch.setattr(component_workflow, "check_bom_board", gate("G2"))
    monkeypatch.setattr(component_workflow, "check_schematic_board", gate("G3"))
    monkeypatch.setattr(component_workflow, "check_simulation_board", gate("G4"))


def _selected_compat_u1() -> str:
    return (
        "ref,variant,rationale\n"
        "U1,synth_opamp_compat,compatible replacement\n"
        "R1,synth_resistor,precision\n"
        "R2,synth_resistor,precision\n"
    )


def test_replace_component_runs_ordered_gates_without_writing_approvals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, board = _workspace(tmp_path, selected=_selected_compat_u1())
    _temp_variant(root, "synth_opamp", "synth_opamp_compat")
    decisions = board / DECISIONS
    decisions.write_text("# operator decision log\n", encoding="utf-8")
    calls: list[str] = []
    _patch_passing_gates(monkeypatch, calls)

    outcome = replace_component(root, _context(root), "U1", variant="synth_opamp_compat")

    assert outcome.ok is True
    assert outcome.action == "replace"
    assert outcome.ref == "U1"
    assert outcome.edit is not None and outcome.edit.check_error is None
    assert [gate.gate for gate in outcome.gates] == ["circuit", "G2", "G3", "G4"]
    assert all(gate.ok for gate in outcome.gates)
    assert calls == ["G2", "G3", "G4"]
    document = cast(dict[str, object], yaml.safe_load((board / CIRCUIT).read_text()))
    parts = cast(dict[str, object], document["parts"])
    assert parts["U1"] == "synth_opamp_compat"
    assert decisions.read_text(encoding="utf-8") == "# operator decision log\n"

    payload = outcome.to_dict()
    assert payload["action"] == "replace"
    assert payload["ref"] == "U1"
    assert payload["ok"] is True
    assert cast(dict[str, object], payload["edit"])["dry_run"] is False
    assert cast(dict[str, object], payload["sync"])["report_only"] is True
    assert [
        cast(dict[str, object], gate)["gate"] for gate in cast(list[object], payload["gates"])
    ] == [
        "circuit",
        "G2",
        "G3",
        "G4",
    ]
    json.dumps(payload)


def test_replace_component_dry_run_writes_nothing_and_skips_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, board = _workspace(tmp_path)
    _temp_variant(root, "synth_opamp", "synth_opamp_compat")
    calls: list[str] = []
    _patch_passing_gates(monkeypatch, calls)
    before = _snapshot(root)

    outcome = replace_component(
        root, _context(root), "U1", variant="synth_opamp_compat", dry_run=True
    )

    assert outcome.ok is True
    assert outcome.edit is not None and outcome.edit.dry_run is True
    assert outcome.sync is None
    assert outcome.gates == ()
    assert outcome.next_steps == ()
    assert calls == []
    assert _snapshot(root) == before
    assert not (board / DECISIONS).exists()


def test_sync_report_only_then_apply_sweep(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    selected = (
        "ref,variant,rationale\n"
        "U1,synth_opamp,low offset\n"
        "R1,synth_resistor,precision\n"
        "R2,synth_resistor_compat,precision\n"
    )
    root, board = _workspace(tmp_path, local_parts="[J9, X2]", selected=selected)
    _temp_variant(root, "synth_resistor", "synth_resistor_compat")
    calls: list[str] = []
    _patch_passing_gates(monkeypatch, calls)

    report_only = replace_component(
        root, _context(root), "R2", variant="synth_resistor_compat", apply_sweep=False
    )
    assert report_only.ok is True
    assert report_only.sync is not None
    assert report_only.sync.report_only is True
    assert report_only.sync.applied == ()
    assert any(
        finding.path == "board.yaml" and "remove 'X2'" in finding.message
        for finding in report_only.sync.findings
    )
    assert "X2" in (board / "board.yaml").read_text(encoding="utf-8")
    assert any("pcb circuit sync --apply-sweep" in step for step in report_only.next_steps)
    assert not (board / DECISIONS).exists()

    applied = replace_component(
        root, _context(root), "R2", variant="synth_resistor_compat", apply_sweep=True
    )
    assert applied.ok is True
    assert applied.sync is not None
    assert applied.sync.report_only is False
    assert "board.yaml" in applied.sync.applied
    assert not any(
        finding.path == "board.yaml" and "X2" in finding.message
        for finding in applied.sync.findings
    )
    assert "X2" not in (board / "board.yaml").read_text(encoding="utf-8")
    assert not (board / DECISIONS).exists()


def test_swap_component_edits_moves_local_part_and_applies_sweep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    layout = """date: "2026-12-31"
sheets:
  amp: [U1]
  passive: [R1, R2]
  io: [J8]
"""
    root, board = _workspace(tmp_path, layout=layout)
    calls: list[str] = []
    _patch_passing_gates(monkeypatch, calls)

    outcome = swap_component(
        root,
        _context(root),
        "J9",
        "J8",
        local=True,
        value="HEADER",
        symbol="local:SYNTH_HEADER",
        footprint="local:CONN_1X02",
        inherit_nets=True,
        apply_sweep=True,
    )

    assert outcome.ok is True
    assert outcome.action == "swap"
    assert outcome.ref == "J8"
    assert outcome.replaced_ref == "J9"
    assert [gate.gate for gate in outcome.gates] == ["circuit", "G2", "G3", "G4"]
    assert calls == ["G2", "G3", "G4"]
    document = cast(dict[str, object], yaml.safe_load((board / CIRCUIT).read_text()))
    assert "J9" not in cast(dict[str, object], document["parts"])
    assert "J8" in cast(dict[str, object], document["parts"])
    manifest = (board / "board.yaml").read_text(encoding="utf-8")
    assert "local_parts: [J8]" in manifest
    payload = outcome.to_dict()
    assert payload["action"] == "swap"
    assert payload["ref"] == "J8"
    assert payload["replaced_ref"] == "J9"
    assert not (board / DECISIONS).exists()


def test_add_component_edits_syncs_and_runs_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    selected = _DEFAULT_SELECTED + "R3,synth_resistor,new resistor\n"
    root, board = _workspace(tmp_path, selected=selected, layout=_LAYOUT_WITH_R3)
    calls: list[str] = []
    _patch_passing_gates(monkeypatch, calls)

    outcome = add_component(
        root,
        _context(root),
        "R3",
        variant="synth_resistor",
        pin_nets={"1": "OUT", "2": "GND"},
    )

    assert outcome.ok is True
    assert outcome.action == "add"
    assert outcome.ref == "R3"
    assert [gate.gate for gate in outcome.gates] == ["circuit", "G2", "G3", "G4"]
    assert calls == ["G2", "G3", "G4"]
    document = cast(dict[str, object], yaml.safe_load((board / CIRCUIT).read_text()))
    assert "R3" in cast(dict[str, object], document["parts"])
    nets = cast(dict[str, list[dict[str, object]]], document["nets"])
    assert {"ref": "R3", "pin": "1"} in nets["OUT"]
    assert {"ref": "R3", "pin": "2"} in nets["GND"]
    assert not (board / DECISIONS).exists()


def test_remove_component_edits_syncs_and_runs_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    selected = "ref,variant,rationale\nU1,synth_opamp,low offset\nR2,synth_resistor,precision\n"
    root, board = _workspace(tmp_path, selected=selected, layout=_LAYOUT_WITHOUT_R1)
    calls: list[str] = []
    _patch_passing_gates(monkeypatch, calls)

    outcome = remove_component(root, _context(root), "R1", merge=("VIN", "MID"))

    assert outcome.ok is True
    assert outcome.action == "remove"
    assert outcome.ref == "R1"
    assert [gate.gate for gate in outcome.gates] == ["circuit", "G2", "G3", "G4"]
    assert calls == ["G2", "G3", "G4"]
    document = cast(dict[str, object], yaml.safe_load((board / CIRCUIT).read_text()))
    assert "R1" not in cast(dict[str, object], document["parts"])
    assert "VIN" not in cast(dict[str, object], document["nets"])
    assert not (board / DECISIONS).exists()


def test_check_component_stops_after_approval_failure_and_never_writes_decisions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, board = _workspace(tmp_path)
    calls: list[str] = []

    def circuit(_root: Path, _context: Context) -> object:
        calls.append("circuit")
        return object()

    def bom(_root: Path, _context: Context) -> object:
        calls.append("G2")
        raise BomError(
            "G2: no G2 approval recorded in spec/decisions.md; approve the artifact first"
        )

    def schematic(_root: Path, _context: Context) -> object:
        calls.append("G3")
        return object()

    def simulation(_root: Path, _context: Context) -> object:
        calls.append("G4")
        return object()

    monkeypatch.setattr(component_workflow, "check_circuit", circuit)
    monkeypatch.setattr(component_workflow, "check_bom_board", bom)
    monkeypatch.setattr(component_workflow, "check_schematic_board", schematic)
    monkeypatch.setattr(component_workflow, "check_simulation_board", simulation)

    outcome = check_component(root, _context(root), "U1")

    assert outcome.ok is False
    assert [gate.gate for gate in outcome.gates] == ["circuit", "G2"]
    assert outcome.gates[0].ok is True
    assert outcome.gates[1].ok is False
    assert outcome.gates[1].approval_required is True
    assert calls == ["circuit", "G2"]
    assert any(
        "record a fresh G2 approval in spec/decisions.md" in step
        and "pcb component check U1" in step
        for step in outcome.next_steps
    )
    assert not (board / DECISIONS).exists()


def test_check_component_stops_after_nonapproval_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, _board = _workspace(tmp_path)
    calls: list[str] = []
    monkeypatch.setattr(
        component_workflow, "check_circuit", lambda _r, _c: calls.append("circuit") or object()
    )
    monkeypatch.setattr(
        component_workflow, "check_bom_board", lambda _r, _c: calls.append("G2") or object()
    )

    def schematic(_root: Path, _context: Context) -> object:
        calls.append("G3")
        raise SchematicError("G3: schematic approval differs from the current hash")

    def simulation(_root: Path, _context: Context) -> object:
        calls.append("G4")
        return object()

    monkeypatch.setattr(component_workflow, "check_schematic_board", schematic)
    monkeypatch.setattr(component_workflow, "check_simulation_board", simulation)

    outcome = check_component(root, _context(root))

    assert outcome.ok is False
    assert [gate.gate for gate in outcome.gates] == ["circuit", "G2", "G3"]
    assert outcome.gates[-1].approval_required is True
    assert calls == ["circuit", "G2", "G3"]
    assert outcome.next_steps


@pytest.mark.parametrize(
    ("argv", "tokens"),
    [
        (["component", "--help"], ["add", "replace", "swap", "remove", "check"]),
        (
            ["component", "replace", "--help"],
            ["--variant", "--value", "--apply-sweep", "--dry-run"],
        ),
        (
            ["component", "swap", "--help"],
            ["--new", "--inherit-nets", "--apply-sweep", "--dry-run"],
        ),
        (["circuit", "ref", "replace", "--help"], ["--variant", "--value", "--dry-run"]),
    ],
)
def test_component_cli_help(
    argv: list[str], tokens: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as error:
        main(argv)
    assert error.value.code == 0
    help_text = capsys.readouterr().out
    for token in tokens:
        assert token in help_text


def test_component_cli_dry_run_leaves_diff_empty(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root, board = _workspace(tmp_path)
    _temp_variant(root, "synth_opamp", "synth_opamp_compat")
    before = _snapshot(root)
    monkeypatch.chdir(root)

    assert (
        main(
            [
                "component",
                "replace",
                "U1",
                "--variant",
                "synth_opamp_compat",
                "--dry-run",
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "DRY-RUN: replace U1" in out
    outcome_line = next(line for line in out.splitlines() if line.startswith("outcome: "))
    payload = cast(dict[str, object], json.loads(outcome_line.removeprefix("outcome: ")))
    assert payload["action"] == "replace"
    assert payload["ref"] == "U1"
    assert payload["ok"] is True
    assert cast(dict[str, object], payload["edit"])["dry_run"] is True
    assert payload["gates"] == []
    assert payload["next_steps"] == []
    assert _snapshot(root) == before
    assert not (board / DECISIONS).exists()


def test_component_cli_swap_dry_run_reports_replaced_ref(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root, board = _workspace(tmp_path)
    before = _snapshot(root)
    monkeypatch.chdir(root)

    assert (
        main(
            [
                "component",
                "swap",
                "J9",
                "--new",
                "J8",
                "--local",
                "--value",
                "HEADER",
                "--symbol",
                "local:SYNTH_HEADER",
                "--footprint",
                "local:CONN_1X02",
                "--inherit-nets",
                "--dry-run",
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "DRY-RUN: swap J8 (replaces J9)" in out
    outcome_line = next(line for line in out.splitlines() if line.startswith("outcome: "))
    payload = cast(dict[str, object], json.loads(outcome_line.removeprefix("outcome: ")))
    assert payload["action"] == "swap"
    assert payload["ref"] == "J8"
    assert payload["replaced_ref"] == "J9"
    assert payload["ok"] is True
    assert _snapshot(root) == before
    assert not (board / DECISIONS).exists()


def test_component_cli_success_and_failure_exit_codes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root, _board = _workspace(tmp_path, selected=_selected_compat_u1())
    _temp_variant(root, "synth_opamp", "synth_opamp_compat")
    calls: list[str] = []
    _patch_passing_gates(monkeypatch, calls)
    monkeypatch.chdir(root)

    assert main(["component", "replace", "U1", "--variant", "synth_opamp_compat"]) == 0
    out = capsys.readouterr().out
    assert "gate G2: PASS" in out
    outcome_line = next(line for line in out.splitlines() if line.startswith("outcome: "))
    payload = cast(dict[str, object], json.loads(outcome_line.removeprefix("outcome: ")))
    assert payload["ok"] is True
    assert len(cast(list[object], payload["gates"])) == 4

    def failing_bom(_root: Path, _context: Context) -> object:
        raise BomError("G2: no G2 approval recorded in spec/decisions.md")

    monkeypatch.setattr(component_workflow, "check_bom_board", failing_bom)
    assert (
        main(
            [
                "circuit",
                "ref",
                "replace",
                "U1",
                "--variant",
                "synth_opamp_compat",
                "--dry-run",
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert main(["component", "check", "U1"]) == 1
    captured = capsys.readouterr()
    assert "gate G2: FAIL" in captured.out
    outcome_line = next(line for line in captured.out.splitlines() if line.startswith("outcome: "))
    payload = cast(dict[str, object], json.loads(outcome_line.removeprefix("outcome: ")))
    assert payload["ok"] is False
    assert payload["next_steps"]
    assert main(["component", "replace", "U1", "--variant", "no_such_variant"]) == 1
    assert "FAIL:" in capsys.readouterr().err


def test_circuit_ref_replace_cli_dry_run_writes_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root, board = _workspace(tmp_path)
    _temp_variant(root, "synth_opamp", "synth_opamp_compat")
    before = _snapshot(root)
    monkeypatch.chdir(root)

    assert (
        main(
            [
                "circuit",
                "ref",
                "replace",
                "U1",
                "--variant",
                "synth_opamp_compat",
                "--dry-run",
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "DRY-RUN: circuit" in out
    assert _snapshot(root) == before
    assert not (board / DECISIONS).exists()
