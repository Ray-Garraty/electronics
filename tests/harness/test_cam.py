from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from harness.cli.main import main
from harness.gates.cam import (
    MILLPROJECT_PATH,
    REPORT_PATH,
    CamError,
    check_g7,
)
from harness.gates.fabrication import check_g6
from harness.gates.gcode import (
    GcodeError,
    GcodeExpectation,
    GcodeLimits,
    _tool_diameters,
    lint_gcode,
    load_dialect,
)
from harness.gates.invariants import render_board
from harness.gates.layout_gate import G5Error, check_g5
from harness.gates.netlist import load_netlist
from harness.gates.schematic import export_netlist
from harness.resolve.context import Context, resolve_context
from harness.stages.machine import derive_board

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
REPO_ROOT = Path(__file__).parents[2]
BOARD = Path("boards") / "synth_board"
DECISIONS = BOARD / "spec" / "decisions.md"
PCB = BOARD / "design" / "board.kicad_pcb"
CONSTRAINTS = BOARD / "design" / "machine_constraints.json"
OVERLAYS = BOARD / "cam" / "overrides.yaml"
GERBER = BOARD / "fabrication" / "gerbers" / "copper_front.gbr"
TEMPLATE = Path("lib") / "machine" / "synth_mill" / "millproject.template"
_HASH = re.compile(r"([a-z_]+_sha256)=([0-9a-f]{64})")

LIMITS = GcodeLimits(
    max_z_cut_mm=-1.9,
    z_safe_mm=2.0,
    z_change_mm=50.0,
    max_feed_xy_mm_min=400.0,
    max_feed_z_mm_min=200.0,
    max_spindle_rpm=12000,
)
ISOLATION = GcodeExpectation(
    kind="isolation",
    depth_mm=-0.12,
    diameter_mm=0.238564,
)
OUTLINE = GcodeExpectation(
    kind="outline",
    depth_mm=-1.9,
    diameter_mm=0.8,
    max_stepdown_mm=0.4,
)
DIALECT = load_dialect(REPO_ROOT, "grbl_1_1")
VALID = (
    "(MSG, Change tool bit to mill diameter 0.23856mm)\n"
    "G21\n"
    "G90\n"
    "G00 S12000\n"
    "G00 Z50.00000\n"
    "G00 Z2.00000\n"
    "G00 X0.00000 Y0.00000\n"
    "G01 F200.00000\n"
    "G01 Z-0.12000\n"
    "G01 F400.00000\n"
    "G01 X10.00000 Y10.00000\n"
    "G00 Z2.00000\n"
    "M2\n"
)


def _workspace(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    shutil.copytree(REPO_ROOT / "lib" / "gcode", root / "lib" / "gcode")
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


def _g5_pass(root: Path) -> None:
    with pytest.raises(G5Error) as failure:
        check_g5(root, _context(root))
    hashes = dict(_HASH.findall(str(failure.value)))
    assert set(hashes) == {"board_sha256", "svg_sha256", "constraints_sha256"}
    _approve_g5(root, hashes)


def _ready(root: Path) -> None:
    _setup(root)
    _g5_pass(root)


def _g6(root: Path) -> None:
    check_g6(root, root / BOARD, "synth_board", "milled_single_sided")


def _g7(root: Path):
    return check_g7(root, root / BOARD, "synth_board", "synth_mill")


def test_g7_passes_and_writes_artifacts(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _ready(root)
    _g6(root)
    result = _g7(root)
    assert result.isolation.min_z_mm == pytest.approx(-0.12)
    assert result.outline.min_z_mm == pytest.approx(-1.9)
    assert len(result.drills) == 1
    drill = result.drills[0]
    assert drill.path.as_posix() == "gcode/02_drill.nc"
    assert [tool.diameter_mm for tool in drill.tools] == [pytest.approx(0.8)]
    assert [tool.hole_count for tool in drill.tools] == [5]
    assert drill.lint.min_z_mm == pytest.approx(-1.9)
    assert "G81" not in drill.lint.codes
    assert "G91.1" not in drill.lint.codes
    assert "G64" not in result.isolation.codes
    assert "M6" not in result.isolation.codes
    assert result.dialect_id == "grbl_1_1"
    assert "--nog64" in result.generator_flags
    assert "--nom6" in result.generator_flags
    assert result.isolation_path.is_file()
    isolation_text = result.isolation_path.read_text(encoding="utf-8")
    assert "Pass 50% done" not in isolation_text
    assert "Pass 75% done" not in isolation_text
    assert isolation_text.count("M0") == 1
    assert "G01 Z-0.12000" in isolation_text
    assert "start )" not in isolation_text
    assert "V-bit 0.1 мм, 60°" in isolation_text
    assert "Change tool bit to mill diameter" not in isolation_text
    assert "G01 Z1.00000" in isolation_text
    assert "G01 F50.00000" in isolation_text
    assert (root / BOARD / MILLPROJECT_PATH).is_file()
    assert (root / BOARD / REPORT_PATH).is_file()
    report = (root / BOARD / REPORT_PATH).read_text(encoding="utf-8")
    assert result.constraints_sha256 in report
    assert "gcode_dialect: grbl_1_1" in report
    assert "gcode/02_drill.nc" in report
    assert "board_size_mm:" in report
    assert result.dialect_sha256 in report
    assert result.mirror_axis_mm == 0.0


def test_g7_two_sided_exports_back_isolation(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    manifest = root / BOARD / "board.yaml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8")
        .replace("process: milled_single_sided", "process: milled_two_sided")
        .replace("back_copper: floating", "back_copper: signal"),
        encoding="utf-8",
    )
    _ready(root)
    check_g6(root, root / BOARD, "synth_board", "milled_two_sided")
    result = check_g7(root, root / BOARD, "synth_board", "synth_mill")
    assert result.isolation_back is not None
    assert result.isolation_back_path is not None
    assert result.isolation_back_path.is_file()
    assert result.isolation_back.min_z_mm == pytest.approx(-0.12)
    assert result.isolation_back.min_x_mm >= 0
    assert result.isolation_back.min_y_mm >= 0
    back_text = result.isolation_back_path.read_text(encoding="utf-8")
    assert "Pass 75% done" not in back_text
    assert back_text.count("M0") == 1
    assert result.mirror_axis_mm == pytest.approx(
        (result.outline.min_x_mm + result.outline.max_x_mm) / 2.0
    )
    report = (root / BOARD / REPORT_PATH).read_text(encoding="utf-8")
    assert "gcode/03_isolation_back.nc" in report
    assert "mirror_axis_mm" in report


def test_g7_requires_g6_outputs(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _ready(root)
    with pytest.raises(CamError, match="run pcb gerbers"):
        _g7(root)


def test_g7_requires_g5_approval(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _setup(root)
    with pytest.raises(CamError, match="no G5 approval"):
        _g7(root)


def test_g7_refuses_stale_constraints(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _ready(root)
    _g6(root)
    path = root / CONSTRAINTS
    text = path.read_text(encoding="utf-8").replace('"z_work_mm": -0.12', '"z_work_mm": -0.13')
    _write(path, text)
    with pytest.raises(CamError, match="edited after derivation"):
        _g7(root)


def test_g7_refuses_constraints_hash_mismatch(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _ready(root)
    _g6(root)
    path = root / DECISIONS
    text = path.read_text(encoding="utf-8")
    text = re.sub(r'constraints_sha256: "[0-9a-f]{64}"', f'constraints_sha256: "{"1" * 64}"', text)
    _write(path, text)
    with pytest.raises(CamError, match="differs from the G5-approved"):
        _g7(root)


def test_g7_refuses_tampered_gerber(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _ready(root)
    _g6(root)
    path = root / GERBER
    path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(CamError, match="modified after G6"):
        _g7(root)


def test_g7_refuses_unknown_template_placeholder(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _ready(root)
    _g6(root)
    path = root / TEMPLATE
    path.write_text(path.read_text(encoding="utf-8") + "unknown = {{NOPE}}\n", encoding="utf-8")
    with pytest.raises(CamError, match="unknown placeholder"):
        _g7(root)


def test_cam_override_lowers_feed(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _ready(root)
    _g6(root)
    _write(root / OVERLAYS, "mill_feed: 300\n")
    result = _g7(root)
    assert result.settings.mill_feed_mm_min == 300


def test_cam_override_above_limit_fails(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _ready(root)
    _g6(root)
    _write(root / OVERLAYS, "mill_feed: 500\n")
    with pytest.raises(CamError, match="outside"):
        _g7(root)


def test_drill_tool_list_reads_all_bracketed_sizes() -> None:
    comments = "( Bit sizes: [0.4mm] [0.7mm] [1mm] [1.8mm] [3mm] )"
    assert _tool_diameters("drill", comments) == (0.4, 0.7, 1.0, 1.8, 3.0)


def test_linter_accepts_valid_isolation() -> None:
    result = lint_gcode(VALID, LIMITS, ISOLATION, DIALECT)
    assert result.min_z_mm == pytest.approx(-0.12)
    assert result.max_feed_mm_min == pytest.approx(400)
    assert result.max_plunge_feed_mm_min == pytest.approx(200)


def _outline_gcode(levels: list[float]) -> str:
    lines = [
        "(MSG, cutter diameter 0.8 mm)",
        "G21",
        "G90",
        "G00 S12000",
        "G00 Z50.00000",
        "G00 Z2.00000",
        "G00 X0.00000 Y0.00000",
    ]
    for level in levels:
        lines.extend(
            [
                "G01 F200.00000",
                f"G01 Z{level:.5f}",
                "G01 F400.00000",
                "G01 X10.00000 Y0.00000",
                "G00 Z2.00000",
                "G00 X0.00000 Y0.00000",
            ]
        )
    lines.append("M2")
    return "\n".join(lines) + "\n"


def test_linter_accepts_multipass_outline() -> None:
    text = _outline_gcode([-0.4, -0.8, -1.2, -1.6, -1.9])
    result = lint_gcode(text, LIMITS, OUTLINE, DIALECT)
    assert result.min_z_mm == pytest.approx(-1.9)


def test_linter_rejects_single_pass_outline() -> None:
    text = _outline_gcode([-1.9])
    with pytest.raises(GcodeError, match="cut-infeed"):
        lint_gcode(text, LIMITS, OUTLINE, DIALECT)


def test_linter_rejects_stepdown_over_limit() -> None:
    text = _outline_gcode([-0.5, -1.9])
    with pytest.raises(GcodeError, match="cut-infeed"):
        lint_gcode(text, LIMITS, OUTLINE, DIALECT)


def test_linter_rejects_unsupported_code() -> None:
    with pytest.raises(GcodeError, match="unsupported G-code"):
        lint_gcode(VALID.replace("G21\n", "G81\n"), LIMITS, ISOLATION, DIALECT)


def test_linter_rejects_z_excursion() -> None:
    with pytest.raises(GcodeError, match="outside"):
        lint_gcode(VALID.replace("Z-0.12000", "Z-2.00000"), LIMITS, ISOLATION, DIALECT)


def test_linter_rejects_missing_retract() -> None:
    text = VALID.replace("\nG00 Z2.00000\nM2", "\nG00 X5.00000 Y5.00000\nM2")
    with pytest.raises(GcodeError, match="without a safe retract"):
        lint_gcode(text, LIMITS, ISOLATION, DIALECT)


def test_linter_rejects_depth_mismatch() -> None:
    with pytest.raises(GcodeError, match="require"):
        lint_gcode(VALID.replace("Z-0.12000", "Z-0.10000"), LIMITS, ISOLATION, DIALECT)


def test_linter_rejects_clearance_mismatch() -> None:
    with pytest.raises(GcodeError, match="uses diameter"):
        lint_gcode(VALID.replace("0.23856", "0.20000"), LIMITS, ISOLATION, DIALECT)


def test_linter_rejects_feed_over_max() -> None:
    with pytest.raises(GcodeError, match="max_feed_xy"):
        lint_gcode(VALID.replace("F400.00000", "F500.00000"), LIMITS, ISOLATION, DIALECT)


def test_linter_rejects_plunge_over_max() -> None:
    text = VALID.replace("G01 F200.00000", "G01 F400.00000")
    with pytest.raises(GcodeError, match="plunge feed"):
        lint_gcode(text, LIMITS, ISOLATION, DIALECT)


def test_linter_rejects_spindle_over_max() -> None:
    with pytest.raises(GcodeError, match="spindle"):
        lint_gcode(VALID.replace("S12000", "S20000"), LIMITS, ISOLATION, DIALECT)


def test_linter_accepts_tool_word_without_tool_change() -> None:
    text = VALID.replace("G21\n", "G21\nT1\n")
    result = lint_gcode(text, LIMITS, ISOLATION, DIALECT)
    assert "M6" not in result.codes


def test_linter_rejects_tool_change_m6() -> None:
    text = VALID.replace("G21\n", "G21\nT1\nM6\n")
    with pytest.raises(GcodeError, match="unsupported M-code"):
        lint_gcode(text, LIMITS, ISOLATION, DIALECT)


def test_linter_rejects_flatcam_tool_length_offset() -> None:
    text = VALID.replace("G21\n", "G21\nG43 H1\n")
    with pytest.raises(GcodeError, match="unsupported word"):
        lint_gcode(text, LIMITS, ISOLATION, DIALECT)


def test_linter_rejects_g64_path_blending() -> None:
    text = VALID.replace("G21\n", "G21\nG64 P0.01\n")
    with pytest.raises(GcodeError, match="unsupported G-code"):
        lint_gcode(text, LIMITS, ISOLATION, DIALECT)


def test_linter_rejects_supported_but_unpermitted_code() -> None:
    text = VALID.replace("G21\n", "G21\nG28\n")
    with pytest.raises(GcodeError, match="not permitted"):
        lint_gcode(text, LIMITS, ISOLATION, DIALECT)


def test_linter_rejects_inverse_time_feed_mode() -> None:
    text = VALID.replace("G21\n", "G21\nG93\n")
    with pytest.raises(GcodeError, match="not permitted"):
        lint_gcode(text, LIMITS, ISOLATION, DIALECT)


def test_linter_rejects_inch_units() -> None:
    text = VALID.replace("G21\n", "G20\n")
    with pytest.raises(GcodeError, match="not permitted"):
        lint_gcode(text, LIMITS, ISOLATION, DIALECT)


def test_linter_accepts_arc_with_offsets() -> None:
    text = VALID.replace(
        "G01 X10.00000 Y10.00000",
        "G02 X10.00000 Y10.00000 I1.00000 J0.00000",
    )
    result = lint_gcode(text, LIMITS, ISOLATION, DIALECT)
    assert "G2" in result.codes


def test_linter_rejects_arc_without_offsets() -> None:
    text = VALID.replace("G01 X10.00000 Y10.00000", "G02 X10.00000 Y10.00000")
    with pytest.raises(GcodeError, match="requires one of"):
        lint_gcode(text, LIMITS, ISOLATION, DIALECT)


def test_linter_rejects_missing_required_word() -> None:
    text = VALID.replace("G21\n", "G4\n")
    with pytest.raises(GcodeError, match="requires word"):
        lint_gcode(text, LIMITS, ISOLATION, DIALECT)


def test_linter_rejects_modal_group_conflict() -> None:
    text = VALID.replace("G90\n", "G90\nG0 G1 X1.0\n")
    with pytest.raises(GcodeError, match="conflicts"):
        lint_gcode(text, LIMITS, ISOLATION, DIALECT)


def test_linter_rejects_word_outside_block_grammar() -> None:
    text = VALID.replace("G21\n", "G21\nG4 P1.0 X1.0\n")
    with pytest.raises(GcodeError, match="not valid"):
        lint_gcode(text, LIMITS, ISOLATION, DIALECT)


def test_linter_rejects_missing_distance_mode() -> None:
    text = VALID.replace("G90\n", "")
    with pytest.raises(GcodeError, match="distance mode"):
        lint_gcode(text, LIMITS, ISOLATION, DIALECT)


def test_linter_rejects_missing_unit_mode() -> None:
    text = VALID.replace("G21\n", "")
    with pytest.raises(GcodeError, match="unit mode"):
        lint_gcode(text, LIMITS, ISOLATION, DIALECT)


def test_linter_rejects_absolute_arc_distance_mode() -> None:
    text = VALID.replace("G21\n", "G21\nG90.1\n")
    with pytest.raises(GcodeError, match="unsupported G-code"):
        lint_gcode(text, LIMITS, ISOLATION, DIALECT)


def test_linter_rejects_sender_program_delimiters() -> None:
    text = "%\n" + VALID + "%\n"
    with pytest.raises(GcodeError, match="unsupported token"):
        lint_gcode(text, LIMITS, ISOLATION, DIALECT)


def test_linter_rejects_unsupported_word() -> None:
    text = VALID.replace("G21\n", "G21\nH1\n")
    with pytest.raises(GcodeError, match="unsupported word"):
        lint_gcode(text, LIMITS, ISOLATION, DIALECT)


def test_cli_gcode_contract(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path)
    _ready(root)
    _g6(root)
    monkeypatch.chdir(root)
    assert main(["gcode"]) == 0
    out = capsys.readouterr().out
    assert "PASS: G7 parser_errors=0" in out
    assert "constraints_sha256=" in out
