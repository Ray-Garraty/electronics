from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest
import yaml

from harness.gates.invariants import render_board
from harness.gates.library import LibraryError, check_g_lib
from harness.gates.schematic import (
    SchematicError,
    check_g3,
    export_netlist,
    require_flat_schematic,
)
from harness.resolve.context import resolve_context
from harness.stages.schematic import render_board as render_schematic_board

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
BOARD = Path("boards") / "synth_board"
SELECTED = BOARD / "bom" / "selected.csv"
SCHEMATIC = BOARD / "design" / "schematic.kicad_sch"
ERC_REPORT = BOARD / "reports" / "erc_report.md"
JUSTIFICATIONS = BOARD / "design" / "justifications.yaml"
DECISIONS = BOARD / "spec" / "decisions.md"

DEFAULT_SELECTED = (
    "ref,variant,rationale\n"
    "U1,synth_opamp,low offset\n"
    "R4,synth_resistor,precision\n"
    "J1,synth_header,standard header\n"
)
_HASH = re.compile(r"([a-z_]+_sha256)=([0-9a-f]{64})")


def _workspace(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    manifest = root / BOARD / "board.yaml"
    text = manifest.read_text(encoding="utf-8").replace("local_parts: []", "local_parts: [J9]")
    manifest.write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    return root


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _write_bom(root: Path, selected: str = DEFAULT_SELECTED) -> None:
    _write(root / SELECTED, selected)


def _render_and_approve_g1(root: Path) -> None:
    rendered = render_board(root / BOARD)
    _write(
        root / DECISIONS,
        "# Decision log\n\n"
        "```yaml\n"
        "gate: G1\n"
        "approved: true\n"
        "date: 2026-12-06\n"
        "actor: operator\n"
        "rationale: Approved the rendered invariant checklist.\n"
        f"invariants_sha256: {rendered.invariants_sha256}\n"
        f"invariants_md_sha256: {rendered.invariants_md_sha256}\n"
        "```\n",
    )


def _hashes_from_error(message: str) -> dict[str, str]:
    return dict(_HASH.findall(message))


def _write_g3_approval(root: Path, hashes: dict[str, str]) -> None:
    path = root / DECISIONS
    existing = path.read_text(encoding="utf-8")
    _write(
        path,
        existing
        + "\n```yaml\n"
        + "gate: G3\n"
        + "approved: true\n"
        + "date: 2026-12-06\n"
        + "actor: operator\n"
        + "rationale: Approved the schematic SVG after review.\n"
        + f"schematic_sha256: {hashes['schematic_sha256']}\n"
        + f"netlist_sha256: {hashes['netlist_sha256']}\n"
        + f"svg_sha256: {hashes['svg_sha256']}\n"
        + f"schematic_json_sha256: {hashes['schematic_json_sha256']}\n"
        + "```\n",
    )


def _check(root: Path):
    context = resolve_context(root, "synth_board", {})
    return check_g3(root, context)


def _approve_and_check(root: Path):
    _render_and_approve_g1(root)
    with pytest.raises(SchematicError) as failure:
        _check(root)
    hashes = _hashes_from_error(str(failure.value))
    assert set(hashes) == {
        "schematic_sha256",
        "netlist_sha256",
        "svg_sha256",
        "schematic_json_sha256",
    }
    _write_g3_approval(root, hashes)
    return _check(root)


def test_g_lib_accepts_exact_variant_pair(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _write_bom(root)
    result = check_g_lib(root, root / BOARD, ())
    assert result.placed == 3
    assert result.selected == 3
    assert result.local == 0
    assert set(result.variants) == {"synth_opamp", "synth_resistor", "synth_header"}


def test_wrong_variant_fails_g_lib(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _write_bom(root, DEFAULT_SELECTED.replace("U1,synth_opamp", "U1,synth_opamp_alt"))
    with pytest.raises(LibraryError, match="requires 'local:SYNTH_OPAMP_ALT'"):
        check_g_lib(root, root / BOARD, ())


def test_wrong_footprint_fails_g_lib(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _write_bom(root)
    path = root / SCHEMATIC
    path.write_text(
        path.read_text(encoding="utf-8").replace("local:SOT-23-5", "local:SOT-23-6"),
        encoding="utf-8",
    )
    with pytest.raises(LibraryError, match="uses footprint 'local:SOT-23-6'"):
        check_g_lib(root, root / BOARD, ())


def test_missing_embedded_symbol_fails_g_lib(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _write_bom(root)
    path = root / SCHEMATIC
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            '(lib_id "local:SYNTH_OPAMP")', '(lib_id "local:MISSING_OPAMP")'
        ),
        encoding="utf-8",
    )
    with pytest.raises(LibraryError, match="not embedded in lib_symbols"):
        check_g_lib(root, root / BOARD, ())


def test_unplaced_bom_part_fails_g_lib(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _write_bom(
        root,
        DEFAULT_SELECTED + "U2,synth_opamp,low offset\n",
    )
    with pytest.raises(LibraryError, match="'U2' is not placed"):
        check_g_lib(root, root / BOARD, ())


def test_placed_part_outside_bom_and_local_fails_g_lib(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _write_bom(
        root,
        "ref,variant,rationale\nU1,synth_opamp,low offset\nR4,synth_resistor,precision\n",
    )
    with pytest.raises(LibraryError, match=r"neither in bom/selected\.csv"):
        check_g_lib(root, root / BOARD, ())


def test_local_part_is_accepted(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _write_bom(
        root,
        "ref,variant,rationale\nU1,synth_opamp,low offset\nR4,synth_resistor,precision\n",
    )
    board_yaml = root / BOARD / "board.yaml"
    document = yaml.safe_load(board_yaml.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    document["local_parts"] = ["J1"]
    board_yaml.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    result = check_g_lib(root, root / BOARD, ("J1",))
    assert result.local == 1
    assert result.placed == 3


def test_committed_schematic_must_be_a_single_flat_sheet() -> None:
    require_flat_schematic('(kicad_sch (version 20250114) (paper "A4") (lib_symbols))')
    with pytest.raises(SchematicError, match="single flat sheet"):
        require_flat_schematic(
            '(kicad_sch (version 20250114) (paper "A4") (lib_symbols) '
            '(sheet (property "Sheetfile" "child.kicad_sch")))'
        )


def test_g3_requires_g1_approval(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _write_bom(root)
    with pytest.raises(SchematicError, match="no G1 approval"):
        _check(root)


def test_g3_requires_g3_approval_and_records_hashes(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _write_bom(root)
    result = _approve_and_check(root)
    assert result.glib.placed == 3
    assert result.erc.errors == ()
    assert {item.type for item in result.erc.warnings} == {
        "footprint_link_issues",
        "lib_symbol_issues",
    }
    assert result.invariants_evaluated == 3
    assert result.connectivity.pins == 12
    assert result.approval.actor == "operator"
    for digest in (
        result.schematic_sha256,
        result.netlist_sha256,
        result.svg_sha256,
        result.schematic_json_sha256,
    ):
        assert re.fullmatch(r"[0-9a-f]{64}", digest)
    svg = (root / BOARD / "design" / "schematic.svg").read_text(encoding="utf-8")
    assert 'class="stroked-text"' not in svg
    assert "<text" in svg
    assert "U1" in svg
    assert "SYNTH_OPAMP" in svg
    sidecar = json.loads((root / BOARD / "design" / "schematic.json").read_text(encoding="utf-8"))
    assert {component["ref"] for component in sidecar["components"]} == {"U1", "R4", "J1"}
    assert {net["name"] for net in sidecar["nets"]} == {
        "AIN0",
        "HIZ_IN",
        "INM",
        "OUT",
        "VG",
        "GND",
    }


def test_g3_refuses_a_geometry_violation(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _write_bom(root)
    _render_and_approve_g1(root)
    path = root / SCHEMATIC
    violation = (
        "\t(wire\n"
        "\t\t(pts\n"
        "\t\t\t(xy 12.7 12.7) (xy 13.0 12.7)\n"
        "\t\t)\n"
        "\t\t(stroke\n"
        "\t\t\t(width 0)\n"
        "\t\t\t(type solid)\n"
        "\t\t)\n"
        "\t)\n"
    )
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            "\t(sheet_instances", violation + "\t(sheet_instances"
        ),
        encoding="utf-8",
    )
    with pytest.raises(SchematicError, match="§2: wire endpoint"):
        _check(root)


def test_erc_error_fails_g3(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _write_bom(root)
    path = root / SCHEMATIC
    text = path.read_text(encoding="utf-8")
    orphan = "".join(
        f'\t(label "ORPHAN"\n'
        f"\t\t(at {x} 50.8 0)\n"
        "\t\t(effects\n"
        "\t\t\t(font\n"
        "\t\t\t\t(size 1.27 1.27)\n"
        "\t\t\t)\n"
        "\t\t)\n"
        "\t)\n"
        for x in (50.8, 63.5)
    )
    path.write_text(
        text.replace("\t(sheet_instances", orphan + "\t(sheet_instances"), encoding="utf-8"
    )
    _render_and_approve_g1(root)
    with pytest.raises(SchematicError, match="ERC reported"):
        _check(root)


def test_missing_erc_justification_fails_g3(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _write_bom(root)
    (root / JUSTIFICATIONS).unlink()
    _render_and_approve_g1(root)
    with pytest.raises(SchematicError, match="not justified"):
        _check(root)


def test_g3_regenerates_erc_report_from_justifications(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _write_bom(root)
    _approve_and_check(root)
    (root / ERC_REPORT).unlink()
    _check(root)
    text = (root / ERC_REPORT).read_text(encoding="utf-8")
    types = re.search(r"erc_warning_types: (\d+)", text)
    assert types is not None
    justifications = text.split("## ERC justifications", 1)[1]
    listed = [line for line in justifications.splitlines() if line.startswith("- ")]
    assert len(listed) == int(types.group(1))
    assert "- lib_symbol_issues:" in text
    assert "- footprint_link_issues:" in text


def test_changed_schematic_invalidates_g3_approval(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _write_bom(root)
    _approve_and_check(root)
    path = root / SCHEMATIC
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            '(property "Value" "SYNTH_OPAMP"', '(property "Value" "SYNTH_OPAMP_X"'
        ),
        encoding="utf-8",
    )
    with pytest.raises(SchematicError, match=r"schematic\.kicad_sch hash"):
        _check(root)


def test_svg_timestamp_does_not_invalidate_approval(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _write_bom(root)
    _approve_and_check(root)
    time.sleep(1.1)
    result = _check(root)
    assert result.erc.errors == ()


def test_missing_child_sheet_fails_g_lib(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _write_bom(root)
    path = root / SCHEMATIC
    sheet = (
        "\t(sheet\n"
        '\t\t(property "Sheetfile" "missing.kicad_sch"\n'
        "\t\t\t(at 0 0 0)\n"
        "\t\t\t(effects\n"
        "\t\t\t\t(font\n"
        "\t\t\t\t\t(size 1.27 1.27)\n"
        "\t\t\t\t)\n"
        "\t\t\t)\n"
        "\t\t)\n"
        "\t)\n"
    )
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            "\t(sheet_instances", sheet + "\t(sheet_instances"
        ),
        encoding="utf-8",
    )
    with pytest.raises(LibraryError, match="is missing"):
        check_g_lib(root, root / BOARD, ())


def test_missing_kicad_cli_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _workspace(tmp_path)
    _write_bom(root)
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    with pytest.raises(SchematicError, match="kicad-cli is missing"):
        export_netlist(root / BOARD)


def test_rendered_svg_and_sidecar_are_byte_deterministic(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    context = resolve_context(root, "synth_board", {})
    first = render_schematic_board(context)
    first_svg = first.svg_path.read_bytes()
    first_sidecar = first.sidecar_path.read_bytes()
    assert "textLength=" not in first_svg.decode("utf-8")
    time.sleep(1.1)
    second = render_schematic_board(context)
    assert second.svg_path.read_bytes() == first_svg
    assert second.sidecar_path.read_bytes() == first_sidecar
