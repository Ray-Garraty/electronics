from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from harness.cli.main import main
from harness.gates.invariants import render_board
from harness.gates.layout_gate import REPORT_PATH, G5Error, check_g5
from harness.gates.netlist import Netlist, load_netlist
from harness.gates.parity import (
    ParityError,
    _expected_partition,
    _selected_variants,
    check_parity,
)
from harness.gates.pcb import load_pcb, parse_pcb
from harness.gates.schematic import export_netlist
from harness.resolve.context import Context, resolve_context
from harness.stages.machine import derive_board

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
BOARD = Path("boards") / "synth_board"
DECISIONS = BOARD / "spec" / "decisions.md"
PCB = BOARD / "design" / "board.kicad_pcb"
PROJECT = BOARD / "design" / "board.kicad_pro"
RULES = BOARD / "design" / "rules.kicad_dru"
JUSTIFICATIONS = BOARD / "design" / "justifications.yaml"
_HASH = re.compile(r"([a-z_]+_sha256)=([0-9a-f]{64})")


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


def _context(root: Path) -> Context:
    return resolve_context(root, "synth_board", {})


def _append(root: Path, text: str) -> None:
    path = root / DECISIONS
    existing = path.read_text(encoding="utf-8") if path.is_file() else "# Decision log\n"
    _write(path, existing + text)


def _approve_g1(root: Path) -> None:
    rendered = render_board(root / BOARD)
    _append(
        root,
        "\n```yaml\n"
        "gate: G1\n"
        "approved: true\n"
        "date: 2026-12-06\n"
        "actor: operator\n"
        "rationale: Approved the invariant checklist.\n"
        f'invariants_sha256: "{rendered.invariants_sha256}"\n'
        f'invariants_md_sha256: "{rendered.invariants_md_sha256}"\n'
        "```\n",
    )


def _approve_g3(root: Path) -> None:
    board = root / BOARD
    export_netlist(board)
    netlist_sha = hashlib.sha256(load_netlist(board).canonical().encode("utf-8")).hexdigest()
    schematic_sha = _sha256(board / "design" / "schematic.kicad_sch")
    _append(
        root,
        "\n```yaml\n"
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


def _write_bom(root: Path) -> None:
    _write(
        root / BOARD / "bom" / "selected.csv",
        "ref,variant,rationale\n"
        "U1,synth_opamp,low offset\n"
        "R4,synth_resistor,precision\n"
        "J1,synth_header,standard header\n",
    )


def _setup(root: Path) -> None:
    _write_bom(root)
    derive_board(root, _context(root))
    _approve_g1(root)
    _approve_g3(root)


def _approve_g5(root: Path, hashes: dict[str, str]) -> None:
    _append(
        root,
        "\n```yaml\n"
        "gate: G5\n"
        "approved: true\n"
        "date: 2026-12-06\n"
        "actor: operator\n"
        "rationale: Approved the routed layout.\n"
        f'board_sha256: "{hashes["board_sha256"]}"\n'
        f'svg_sha256: "{hashes["svg_sha256"]}"\n'
        f'constraints_sha256: "{hashes["constraints_sha256"]}"\n'
        "```\n",
    )


def _hashes_from_error(message: str) -> dict[str, str]:
    return dict(_HASH.findall(message))


def _g5_pass(root: Path):
    with pytest.raises(G5Error) as failure:
        check_g5(root, _context(root))
    hashes = _hashes_from_error(str(failure.value))
    assert set(hashes) == {"board_sha256", "svg_sha256", "constraints_sha256"}
    _approve_g5(root, hashes)
    return check_g5(root, _context(root))


def _parse(root: Path):
    return load_pcb(root / BOARD)


def test_parse_pcb_reads_fixture(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    pcb = _parse(root)
    assert {footprint.reference for footprint in pcb.footprints} == {"J1", "R4", "U1"}
    nets = pcb.net_pads()
    assert ("J1", "1") in nets["HIZ_IN"]
    assert ("R4", "2") in nets["AIN0"]
    assert len(pcb.outline) == 4


def test_parity_passes_on_fixture(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _setup(root)
    result = check_parity(root, root / BOARD, ())
    assert result.refs == 3
    assert result.nets == 6
    assert result.approval.actor == "operator"
    report = (root / BOARD / "reports" / "parity_report.md").read_text(encoding="utf-8")
    assert result.netlist_sha256 in report
    assert "| AIN0 | R4.2, U1.3 |" in report


def test_parity_local_part_absent_from_bom_uses_identity_pin_map(tmp_path: Path) -> None:
    board = tmp_path / "board"
    _write(
        board / "bom" / "selected.csv",
        "ref,variant,rationale\nU1,synth_opamp,low offset\n",
    )
    _write(
        board / "bom" / "candidates.csv",
        "block,variant,vendor,sku,price_rub,stock,rationale\n"
        "amp,synth_opamp,chipdip,SKU1,100,10,low offset\n"
        "amp,synth_opamp_alt,chipdip,SKU2,120,5,alternative\n",
    )
    variant_src = FIXTURE / "lib" / "components" / "synth_opamp"
    variant_dst = tmp_path / "lib" / "components" / "synth_opamp"
    variant_dst.parent.mkdir(parents=True)
    shutil.copytree(variant_src, variant_dst)
    netlist = Netlist(
        components={"NT1": frozenset({"1", "2"})},
        nets={
            "AGND": frozenset({("NT1", "1")}),
            "DGND": frozenset({("NT1", "2")}),
        },
    )
    variants, pin_maps = _selected_variants(tmp_path, board, ("NT1",), netlist)
    assert "NT1" not in variants
    assert pin_maps["NT1"] == {"1": "1", "2": "2"}
    expected = _expected_partition(netlist, pin_maps)
    assert expected == {
        "AGND": {("NT1", "1")},
        "DGND": {("NT1", "2")},
    }


def test_parity_requires_g3_approval(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    export_netlist(root / BOARD)
    with pytest.raises(ParityError, match="no G3 approval"):
        check_parity(root, root / BOARD, ())


def test_parity_refuses_stale_netlist(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _setup(root)
    netlist = root / BOARD / "design" / "netlist.net"
    netlist.write_text(
        netlist.read_text(encoding="utf-8").replace("/AIN0", "/AINX"), encoding="utf-8"
    )
    with pytest.raises(ParityError, match=r"netlist\.net hash"):
        check_parity(root, root / BOARD, ())


def test_parity_refuses_stale_schematic(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _setup(root)
    schematic = root / BOARD / "design" / "schematic.kicad_sch"
    schematic.write_text(schematic.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(ParityError, match=r"schematic\.kicad_sch hash"):
        check_parity(root, root / BOARD, ())


def test_parity_rejects_swapped_pin(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _setup(root)
    path = root / PCB
    text = path.read_text(encoding="utf-8")
    marker = '(footprint "local:SOT-23-5"'
    head, tail = text.split(marker, 1)
    tail = tail.replace('(net 4 "INM")', '(net 5 "OUT")', 1)
    _write(path, head + marker + tail)
    with pytest.raises(ParityError, match="pad-to-net partition differs"):
        check_parity(root, root / BOARD, ())


def test_parity_rejects_wrong_footprint(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _setup(root)
    path = root / PCB
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            '(footprint "local:SOT-23-5"', '(footprint "local:SOT-23-6"'
        ),
        encoding="utf-8",
    )
    with pytest.raises(ParityError, match=r"requires 'local:SOT-23-5'"):
        check_parity(root, root / BOARD, ())


def test_parity_rejects_extra_reference(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _setup(root)
    path = root / PCB
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            '(property "Reference" "R4"', '(property "Reference" "R5"'
        ),
        encoding="utf-8",
    )
    with pytest.raises(ParityError, match="R4 is selected but not placed"):
        check_parity(root, root / BOARD, ())


def test_g5_passes_and_records_evidence(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _setup(root)
    result = _g5_pass(root)
    assert result.layout_invariants_evaluated == 2
    assert result.drc.errors == ()
    assert {item.type for item in result.drc.warnings} == {"lib_footprint_issues"}
    report = (root / BOARD / REPORT_PATH).read_text(encoding="utf-8")
    assert result.constraints_sha256 in report
    assert "| netclass Default | 0.238564 | 0.25 | 0.15 |" in report
    assert "- lib_footprint_issues:" in report
    assert result.approval.actor == "operator"


def test_g5_report_includes_advisory_routing_metrics_without_changing_verdict(
    tmp_path: Path,
) -> None:
    root = _workspace(tmp_path)
    _setup(root)
    _g5_pass(root)
    lines = (
        "## Routing quality (advisory)",
        "",
        "- vias: 2",
        "- bends: 7",
        "- detour_ratio: 1.100",
    )
    result = check_g5(root, _context(root), routing_lines=lines)
    report = (root / BOARD / REPORT_PATH).read_text(encoding="utf-8")
    assert "## Routing quality (advisory)" in report
    assert "- vias: 2" in report
    assert result.drc.errors == ()


def test_g5_requires_approval(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _setup(root)
    with pytest.raises(G5Error, match="no G5 approval"):
        check_g5(root, _context(root))


def test_g5_rejects_lowered_netclass(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _setup(root)
    path = root / PROJECT
    document = json.loads(path.read_text(encoding="utf-8"))
    document["net_settings"]["classes"][0]["clearance"] = 0.1
    _write(path, json.dumps(document, indent=2) + "\n")
    with pytest.raises(G5Error, match=r"netclass 'Default'.*clearance"):
        check_g5(root, _context(root))


def test_g5_rejects_rules_mismatch(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _setup(root)
    path = root / RULES
    path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(G5Error, match=r"rules\.kicad_dru does not match"):
        check_g5(root, _context(root))


def test_g5_rejects_stale_project_minima(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _setup(root)
    path = root / PROJECT
    document = json.loads(path.read_text(encoding="utf-8"))
    document["board"]["design_settings"]["rules"]["min_track_width"] = 0.9
    document["net_settings"]["classes"][0]["track_width"] = 0.9
    _write(path, json.dumps(document, indent=2) + "\n")
    with pytest.raises(G5Error, match=r"board\.kicad_pro does not match"):
        check_g5(root, _context(root))


def test_g5_rejects_drc_error(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _setup(root)
    path = root / PCB
    text = path.read_text(encoding="utf-8")
    text = text.replace("(start 45 10)\n\t\t(end 45 12)", "(start 45 10)\n\t\t(end 45 15)")
    _write(path, text)
    with pytest.raises(G5Error, match="DRC reported"):
        check_g5(root, _context(root))


def test_g5_rejects_broken_guard_ring(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _setup(root)
    path = root / PCB
    path.write_text(
        path.read_text(encoding="utf-8").replace("(end 58 2)", "(end 50 2)"),
        encoding="utf-8",
    )
    with pytest.raises(G5Error, match="no closed copper loop"):
        check_g5(root, _context(root))


def test_g5_requires_drc_justification(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _setup(root)
    (root / JUSTIFICATIONS).unlink()
    with pytest.raises(G5Error, match="not justified"):
        check_g5(root, _context(root))


def test_g5_regenerates_drc_report_from_justifications(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _setup(root)
    _g5_pass(root)
    (root / BOARD / REPORT_PATH).unlink()
    check_g5(root, _context(root))
    text = (root / BOARD / REPORT_PATH).read_text(encoding="utf-8")
    assert "## DRC justifications" in text
    assert "- lib_footprint_issues:" in text


def test_g5_svg_timestamp_does_not_invalidate_approval(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _setup(root)
    _g5_pass(root)
    time.sleep(1.1)
    result = check_g5(root, _context(root))
    assert result.drc.errors == ()


def test_g5_changed_board_invalidates_approval(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _setup(root)
    _g5_pass(root)
    path = root / PCB
    path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(G5Error, match=r"board\.kicad_pcb hash"):
        check_g5(root, _context(root))


def test_cli_parity_and_drc_contract(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path)
    _setup(root)
    _g5_pass(root)
    monkeypatch.chdir(root)
    assert main(["parity"]) == 0
    parity_out = capsys.readouterr().out
    assert "PASS: G-Parity" in parity_out
    assert main(["drc"]) == 0
    drc_out = capsys.readouterr().out
    assert "PASS: G5 layout_invariants=2" in drc_out
    assert "svg_sha256=" in drc_out


def test_parse_pcb_rotates_pads_in_kicad_y_down_frame() -> None:
    text = """(kicad_pcb (version 20240108) (generator pcbnew)
  (net 0 "")
  (net 1 "A")
  (footprint "local:X"
    (layer "F.Cu")
    (at 10 10 90)
    (property "Reference" "U1")
    (pad "1" smd rect (at -2 -1 90) (size 1 0.5) (layers "F.Cu") (net 1 "A"))
  )
)"""
    pcb = parse_pcb(text)
    pad = pcb.footprints[0].pads[0]
    assert (round(pad.position.x, 3), round(pad.position.y, 3)) == (9.0, 12.0)
