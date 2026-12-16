from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from harness.cli.main import main
from harness.gates.netlist import load_netlist
from harness.gates.schematic import export_netlist
from harness.gates.simulation import (
    SimulationError,
    check_g4,
    load_plan,
    parse_testbench,
)
from harness.resolve.context import Context, resolve_context
from harness.stages.spec_parse import parse_board

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
BOARD = Path("boards") / "synth_board"
PARSED = BOARD / "spec" / "parsed.json"
TESTBENCH = BOARD / "sim" / "testbench.sp"
DECISIONS = BOARD / "spec" / "decisions.md"


def _workspace(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    return root


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _approve_g3(root: Path) -> None:
    board = root / BOARD
    export_netlist(board)
    netlist_sha = hashlib.sha256(load_netlist(board).canonical().encode("utf-8")).hexdigest()
    schematic_sha = _sha256(board / "design" / "schematic.kicad_sch")
    _write(
        root / DECISIONS,
        "# Decision log\n\n"
        "```yaml\n"
        "gate: G3\n"
        "approved: true\n"
        "date: 2026-12-06\n"
        "actor: operator\n"
        "rationale: Approved the schematic.\n"
        f'schematic_sha256: "{schematic_sha}"\n'
        f'netlist_sha256: "{netlist_sha}"\n'
        f'svg_sha256: "{"0" * 64}"\n'
        "```\n",
    )


def _context(root: Path) -> Context:
    return resolve_context(root, "synth_board", {})


def _check(root: Path):
    return check_g4(root, _context(root))


def _write_ts_document(root: Path, document: dict[str, object]) -> None:
    path = root / BOARD / "spec" / "ts.md"
    block = (
        "```yaml parsed-spec\n"
        + yaml.safe_dump(document, sort_keys=False, allow_unicode=True).rstrip()
        + "\n```"
    )
    text = re.sub(
        r"```yaml parsed-spec\n.*?\n```",
        lambda _match: block,
        path.read_text(encoding="utf-8"),
        count=1,
        flags=re.DOTALL,
    )
    path.write_text(text, encoding="utf-8")
    parse_board(root / BOARD)


def _edit_document(root: Path, mutate) -> None:
    document = json.loads((root / PARSED).read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    mutate(document)
    _write_ts_document(root, document)


def _edit_metric(root: Path, metric_id: str, **changes: object) -> None:
    def mutate(document: dict[str, object]) -> None:
        simulation = document["simulation"]
        assert isinstance(simulation, dict)
        for metric in simulation["metrics"]:
            if metric["id"] == metric_id:
                metric.update(changes)

    _edit_document(root, mutate)


def test_g4_passes_and_writes_verdict(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _approve_g3(root)
    result = _check(root)
    assert len(result.results) == 3
    assert all(item.passed for item in result.results)
    verdict = (root / BOARD / "sim" / "verdict.md").read_text(encoding="utf-8")
    assert "- verdict: PASS" in verdict
    assert (
        "| SIM-001 | Quiescent output sits at half the reference divider | dc | vout_dc | "
        "0.5 | 0.49 | 0.51 | V | PASS |"
    ) in verdict
    assert result.approval.actor == "operator"


def test_g4_requires_g3_approval(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    export_netlist(root / BOARD)
    with pytest.raises(SimulationError, match="no G3 approval"):
        _check(root)


def test_stale_netlist_invalidates_g3_approval(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _approve_g3(root)
    netlist = root / BOARD / "design" / "netlist.net"
    netlist.write_text(
        netlist.read_text(encoding="utf-8").replace("/AIN0", "/AINX"),
        encoding="utf-8",
    )
    with pytest.raises(SimulationError, match=r"netlist\.net hash"):
        _check(root)


def test_changed_schematic_invalidates_g3_approval(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _approve_g3(root)
    schematic = root / BOARD / "design" / "schematic.kicad_sch"
    schematic.write_text(schematic.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(SimulationError, match=r"schematic\.kicad_sch hash"):
        _check(root)


def test_out_of_spec_metric_produces_diff_report(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _approve_g3(root)
    _edit_metric(root, "SIM-001", min=0.6, max=0.7)
    with pytest.raises(SimulationError, match=r"SIM-001.*loop to G3"):
        _check(root)
    verdict = (root / BOARD / "sim" / "verdict.md").read_text(encoding="utf-8")
    assert "- verdict: FAIL" in verdict
    assert "SIM-001 vout_dc: measured 0.5 < min 0.6" in verdict
    assert "loop to G3" in verdict


def test_metric_boundaries_are_inclusive(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _approve_g3(root)
    _edit_metric(root, "SIM-001", min=0.5, max=0.5)
    assert all(item.passed for item in _check(root).results)
    _edit_metric(root, "SIM-001", min=0.5000001, max=0.6)
    with pytest.raises(SimulationError, match="SIM-001"):
        _check(root)


def test_missing_measurement_fails_closed(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _approve_g3(root)
    path = root / TESTBENCH
    path.write_text(
        path.read_text(encoding="utf-8").replace("vout_dc", "vout_other"),
        encoding="utf-8",
    )
    with pytest.raises(SimulationError, match="does not declare it"):
        _check(root)


def test_missing_analysis_fails_closed(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _approve_g3(root)
    path = root / TESTBENCH
    path.write_text(
        path.read_text(encoding="utf-8").replace("ac dec 10 1 1k", ""),
        encoding="utf-8",
    )
    with pytest.raises(SimulationError, match="needs a 'ac' analysis"):
        _check(root)


def test_missing_testbench_fails_closed(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _approve_g3(root)
    (root / TESTBENCH).unlink()
    with pytest.raises(SimulationError, match=r"testbench 'sim/testbench\.sp' is missing"):
        _check(root)


def test_testbench_outside_sim_is_rejected(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _approve_g3(root)

    def mutate(document: dict[str, object]) -> None:
        simulation = document["simulation"]
        assert isinstance(simulation, dict)
        simulation["testbench"] = "sim/../../spec/parsed.sp"

    _edit_document(root, mutate)
    with pytest.raises(SimulationError, match="must live under sim/"):
        load_plan(root / BOARD)


def test_unknown_ts_clause_fails_closed(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _approve_g3(root)
    _edit_metric(root, "SIM-001", ts_clause="TS §9.9")
    with pytest.raises(SimulationError, match=r"cites TS §9\.9"):
        _check(root)


def test_duplicate_metric_id_fails_closed(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _approve_g3(root)
    _edit_metric(root, "SIM-003", id="SIM-001")
    with pytest.raises(SimulationError, match="repeats an id"):
        _check(root)


def test_missing_simulation_plan_fails_closed(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _approve_g3(root)
    _edit_document(root, lambda document: document.pop("simulation"))
    with pytest.raises(SimulationError, match="no simulation plan"):
        _check(root)


def test_missing_ngspice_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _workspace(tmp_path)
    _approve_g3(root)
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    with pytest.raises(SimulationError, match="ngspice is missing"):
        _check(root)


def test_g4_fails_stale_parsed_before_regeneration(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _approve_g3(root)
    path = root / BOARD / "spec" / "ts.md"
    text = path.read_text(encoding="utf-8").replace("min: 0.49", "min: 0.48", 1)
    path.write_text(text, encoding="utf-8")
    with pytest.raises(SimulationError, match="STALE"):
        _check(root)


def test_parse_testbench_reads_control_commands() -> None:
    parsed = parse_testbench(
        "* comment\n"
        ".control\n"
        "dc V1 0 1 0.1\n"
        "meas dc vout find v(out) at=0.5\n"
        "tran 1u 1m\n"
        "meas tran vmax max v(out)\n"
        ".endc\n"
    )
    assert parsed.analyses == frozenset({"dc", "tran"})
    assert parsed.measurements == {"vout": "dc", "vmax": "tran"}
    assert parsed.emitted == frozenset()


def test_parse_testbench_reads_noise_echo() -> None:
    parsed = parse_testbench(
        '.control\nnoise v(out) V1 dec 10 1 1k\necho "onoise_total = $&onoise_total"\n.endc\n'
    )
    assert parsed.analyses == frozenset({"noise"})
    assert parsed.emitted == frozenset({"onoise_total"})


def _set_noise_plan(root: Path) -> None:
    _write(
        root / TESTBENCH,
        "* noise testbench\n"
        "V1 in 0 DC 1 AC 1\n"
        "R1 in out 1k\n"
        "C1 out 0 1u\n"
        ".control\n"
        "noise v(out) V1 dec 10 1 1k\n"
        'echo "onoise_total = $&onoise_total"\n'
        ".endc\n"
        ".end\n",
    )

    def mutate(document: dict[str, object]) -> None:
        simulation = document["simulation"]
        assert isinstance(simulation, dict)
        simulation["metrics"] = [
            {
                "id": "SIM-010",
                "ts_clause": "TS §1.7",
                "statement": "Integrated output noise stays within budget",
                "analysis": "noise",
                "measure": "onoise_total",
                "min": 1e-9,
                "max": 1e-6,
                "unit": "V",
            }
        ]

    _edit_document(root, mutate)


def test_noise_metric_uses_emitted_scalar(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _approve_g3(root)
    _set_noise_plan(root)
    result = _check(root)
    assert [item.metric.id for item in result.results] == ["SIM-010"]
    assert result.results[0].passed


def test_noise_metric_requires_emitted_scalar(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _approve_g3(root)
    _set_noise_plan(root)
    path = root / TESTBENCH
    path.write_text(
        "\n".join(
            line for line in path.read_text(encoding="utf-8").splitlines() if "echo" not in line
        )
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(SimulationError, match="noise analysis to emit"):
        _check(root)


def test_ngspice_failure_writes_fail_verdict(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _approve_g3(root)

    def mutate(document: dict[str, object]) -> None:
        simulation = document["simulation"]
        assert isinstance(simulation, dict)
        simulation["metrics"] = [simulation["metrics"][0]]

    _edit_document(root, mutate)
    (root / TESTBENCH).write_text(
        "* broken deck\n"
        "V1 in 0 DC 1\n"
        "R1 in out 1k\n"
        "R2 out 0 1k\n"
        ".control\n"
        "dc V1 0 1 0.1\n"
        "meas dc vout_dc find v(out) at=0.5\n"
        ".endc\n"
        ".invalid 1\n"
        ".end\n",
        encoding="utf-8",
    )
    with pytest.raises(SimulationError, match="ngspice"):
        _check(root)
    verdict = (root / BOARD / "sim" / "verdict.md").read_text(encoding="utf-8")
    assert "- verdict: FAIL" in verdict
    assert "ngspice" in verdict


def test_cli_sim_contract(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path)
    _approve_g3(root)
    monkeypatch.chdir(root)
    assert main(["sim"]) == 0
    out = capsys.readouterr().out
    assert "PASS: G4 metrics=3" in out
    assert "verdict=boards/synth_board/sim/verdict.md" in out
