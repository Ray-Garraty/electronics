from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from harness.cli.main import main

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
REPO_ROOT = Path(__file__).parents[2]


def _workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    monkeypatch.chdir(root)
    return root


def _declare_local_j9(root: Path) -> None:
    manifest = root / "boards" / "synth_board" / "board.yaml"
    text = manifest.read_text(encoding="utf-8").replace("local_parts: []", "local_parts: [J9]")
    manifest.write_text(text, encoding="utf-8")


def _hash(output: str, name: str) -> str:
    match = re.search(rf"{name}=([0-9a-f]{{64}})", output)
    assert match is not None
    return match.group(1)


def _write_g1_approval(
    root: Path,
    invariants_sha: str,
    markdown_sha: str,
    board_id: str = "synth_board",
) -> None:
    path = root / "boards" / board_id / "spec" / "decisions.md"
    path.write_text(
        "# Decision log\n\n"
        "```yaml\n"
        "gate: G1\n"
        "approved: true\n"
        "date: 2026-12-06\n"
        "actor: operator\n"
        "rationale: Approved the rendered invariant checklist.\n"
        f"invariants_sha256: {invariants_sha}\n"
        f"invariants_md_sha256: {markdown_sha}\n"
        "```\n",
        encoding="utf-8",
    )


def test_status_prints_context_contract(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _workspace(tmp_path, monkeypatch)
    assert main(["status"]) == 0
    out = capsys.readouterr().out
    assert out == "board=synth_board root=boards/synth_board machine=synth_mill stage=0\n"


def test_status_flag_overrides_workspace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    other = root / "boards" / "other_board"
    other.mkdir()
    (other / "board.yaml").write_text(
        "id: other_board\n"
        "machine: synth_mill\n"
        "process: milled_single_sided\n"
        "material:\n"
        "  substrate: FR-4\n"
        "  thickness_mm: 1.5\n"
        "  copper_um_per_side: 18\n"
        "  sides: 2\n"
        "  back_copper: floating\n"
        "  surface_finish: chemical_tin\n"
        "stage: 2\n",
        encoding="utf-8",
    )
    assert main(["status", "--board", "other_board"]) == 0
    out = capsys.readouterr().out
    assert "board=other_board" in out
    assert "stage=2" in out


def test_status_fails_closed_without_selection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    (root / "workspace.yaml").unlink()
    assert main(["status"]) == 1
    assert "FAIL:" in capsys.readouterr().err


def test_new_board_creates_and_resolves(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    assert main(["new-board", "fresh_board", "--machine", "synth_mill"]) == 0
    assert (root / "boards" / "fresh_board" / "board.yaml").is_file()
    assert "board=fresh_board" in capsys.readouterr().out
    assert main(["status", "--board", "fresh_board"]) == 0
    assert "board=fresh_board" in capsys.readouterr().out


def test_regenerate_refuses_dirty_tree(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _workspace(tmp_path, monkeypatch)
    assert main(["regenerate"]) == 1
    assert "committed inputs" in capsys.readouterr().err


def test_check_gitignore(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    shutil.copy2(REPO_ROOT / ".gitignore", root / ".gitignore")
    assert main(["check-gitignore"]) == 0
    assert "PASS" in capsys.readouterr().out


def test_machine_derive_and_check(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    assert main(["machine", "derive"]) == 0
    out = capsys.readouterr().out
    assert "board=synth_board" in out
    assert (root / "boards" / "synth_board" / "design" / "machine_constraints.json").is_file()
    assert (root / "boards" / "synth_board" / "design" / "rules.kicad_dru").is_file()
    assert main(["machine", "check"]) == 0
    assert "PASS: G0" in capsys.readouterr().out


def test_machine_check_rejects_oversized_board(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    parsed = root / "boards" / "synth_board" / "spec" / "parsed.json"
    parsed.write_text(
        '{"schema_version": 1, "board_envelope_mm": [200, 300]}\n',
        encoding="utf-8",
    )
    assert main(["machine", "check"]) == 1
    assert "does not fit stock" in capsys.readouterr().err


def test_machine_check_profile_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _workspace(tmp_path, monkeypatch)
    assert main(["machine", "check", "--machine", "synth_mill"]) == 0
    out = capsys.readouterr().out
    assert "machine=synth_mill" in out
    assert "PASS: G0" in out


def test_machine_check_requires_parsed_spec(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    (root / "boards" / "synth_board" / "spec" / "parsed.json").unlink()
    assert main(["machine", "check"]) == 1
    assert "parsed" in capsys.readouterr().err


def test_datasheet_check_reports_missing_bom(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _workspace(tmp_path, monkeypatch)
    assert main(["datasheet", "check"]) == 1
    err = capsys.readouterr().err
    assert "G-Param" in err
    assert "selected.csv is missing" in err


def test_datasheet_check_passes_with_presence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    component = root / "lib" / "components" / "opa333aidbvr"
    (component / "datasheets").mkdir(parents=True)
    (component / "opa333aidbvr.yaml").write_text("id: opa333aidbvr\n", encoding="utf-8")
    (component / "datasheets" / "doc.page.png").write_text("page", encoding="utf-8")
    (component / "params.yaml").write_text('- id: ib_max\n  raw: "1"\n', encoding="utf-8")
    bom = root / "boards" / "synth_board" / "bom"
    bom.mkdir(parents=True, exist_ok=True)
    (bom / "selected.csv").write_text(
        "ref,variant,rationale\nU1,opa333aidbvr,selected\n", encoding="utf-8"
    )
    (bom / "candidates.csv").write_text(
        "block,variant,vendor,sku,price_rub,stock,rationale\n"
        "amp,opa333aidbvr,on-hand,on-hand,0,1,selected\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    assert main(["datasheet", "check"]) == 0
    out = capsys.readouterr().out
    assert "board=synth_board" in out
    assert "PASS: G-Param" in out


def test_invariants_render_and_g1_check(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    assert main(["invariants", "render"]) == 0
    out = capsys.readouterr().out
    assert "board=synth_board" in out
    assert "invariants_md=boards/synth_board/spec/invariants.md" in out
    invariants_sha = _hash(out, "invariants_sha256")
    markdown_sha = _hash(out, "invariants_md_sha256")
    assert (root / "boards" / "synth_board" / "spec" / "invariants.md").is_file()
    assert main(["invariants", "check"]) == 1
    assert "no G1 approval" in capsys.readouterr().err
    _write_g1_approval(root, invariants_sha, markdown_sha)
    assert main(["invariants", "check"]) == 0
    out = capsys.readouterr().out
    assert "PASS: G1 invariants=5" in out
    assert f"invariants_sha256={invariants_sha}" in out


def test_invariants_check_rejects_unknown_checker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    path = root / "boards" / "synth_board" / "spec" / "invariants.yaml"
    path.write_text(
        path.read_text(encoding="utf-8").replace("check: net_membership", "check: missing_check"),
        encoding="utf-8",
    )
    assert main(["invariants", "check"]) == 1
    assert "not a registered generic checker" in capsys.readouterr().err


def test_new_board_invariants_are_yaml_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    assert main(["new-board", "fresh_board", "--machine", "synth_mill"]) == 0
    capsys.readouterr()
    board = root / "boards" / "fresh_board"
    (board / "spec" / "ts.md").write_text(
        "# Fresh specification\n\n## 2.1 Output\n\nOUT drives the load.\n",
        encoding="utf-8",
    )
    (board / "spec" / "invariants.yaml").write_text(
        "schema_version: 1\n"
        "invariants:\n"
        "  - id: INV-001\n"
        '    ts_clause: "TS §2.1"\n'
        '    statement: "OUT drives the load"\n'
        "    phase: netlist\n"
        "    check: net_membership\n"
        "    target:\n"
        "      net: OUT\n"
        "    params:\n"
        "      includes:\n"
        '        - { ref: U1, pin: "1" }\n'
        "      excludes: []\n"
        "      allow_extra: true\n",
        encoding="utf-8",
    )
    assert main(["invariants", "render", "--board", "fresh_board"]) == 0
    out = capsys.readouterr().out
    _write_g1_approval(
        root,
        _hash(out, "invariants_sha256"),
        _hash(out, "invariants_md_sha256"),
        board_id="fresh_board",
    )
    assert main(["invariants", "check", "--board", "fresh_board"]) == 0
    assert "PASS: G1 invariants=1" in capsys.readouterr().out


def _write_bom(root: Path, selected: str, candidates: str) -> None:
    bom = root / "boards" / "synth_board" / "bom"
    bom.mkdir(parents=True, exist_ok=True)
    (bom / "selected.csv").write_text(selected, encoding="utf-8")
    (bom / "candidates.csv").write_text(candidates, encoding="utf-8")
    (bom / "sourcing_notes.md").write_text("Synthetic sourcing notes.\n", encoding="utf-8")


def test_bom_check_passes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    selected = "ref,variant,rationale\nU1,synth_opamp,low offset\n"
    candidates = (
        "block,variant,vendor,sku,price_rub,stock,rationale\n"
        "amp,synth_opamp,chipdip,SKU1,100,10,low offset\n"
        "amp,synth_opamp_alt,chipdip,SKU2,120,5,alternative\n"
    )
    _write_bom(root, selected, candidates)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    selected_sha = hashlib.sha256(selected.encode("utf-8")).hexdigest()
    candidates_sha = hashlib.sha256(candidates.encode("utf-8")).hexdigest()
    (root / "boards" / "synth_board" / "spec" / "decisions.md").write_text(
        "# Decision log\n\n"
        "```yaml\n"
        "gate: G2\n"
        "approved: true\n"
        "date: 2026-12-06\n"
        "actor: operator\n"
        "rationale: Approved the selected BOM.\n"
        f"selected_sha256: {selected_sha}\n"
        f"candidates_sha256: {candidates_sha}\n"
        "```\n",
        encoding="utf-8",
    )
    assert main(["bom", "check"]) == 0
    out = capsys.readouterr().out
    assert "PASS: G2 selected=1 candidates=2 variants=2" in out


def test_bom_check_rejects_missing_stock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    _write_bom(
        root,
        "ref,variant,rationale\nU1,synth_opamp,low offset\n",
        "block,variant,vendor,sku,price_rub,stock,rationale\n"
        "amp,synth_opamp,chipdip,SKU1,100,0,low offset\n"
        "amp,synth_opamp_alt,chipdip,SKU2,120,5,alternative\n",
    )
    assert main(["bom", "check"]) == 1
    assert "has no stock" in capsys.readouterr().err


def test_erc_requires_g3_approval_and_passes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    bom = root / "boards" / "synth_board" / "bom"
    bom.mkdir(parents=True, exist_ok=True)
    (bom / "selected.csv").write_text(
        "ref,variant,rationale\n"
        "U1,synth_opamp,low offset\n"
        "R4,synth_resistor,precision\n"
        "J1,synth_header,standard header\n",
        encoding="utf-8",
    )
    assert main(["invariants", "render"]) == 0
    out = capsys.readouterr().out
    _write_g1_approval(root, _hash(out, "invariants_sha256"), _hash(out, "invariants_md_sha256"))
    assert main(["erc"]) == 1
    err = capsys.readouterr().err
    assert "no G3 approval" in err
    hashes = dict(re.findall(r"([a-z_]+_sha256)=([0-9a-f]{64})", err))
    assert set(hashes) == {
        "schematic_sha256",
        "netlist_sha256",
        "svg_sha256",
        "schematic_json_sha256",
    }
    decisions = root / "boards" / "synth_board" / "spec" / "decisions.md"
    decisions.write_text(
        decisions.read_text(encoding="utf-8")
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
        encoding="utf-8",
    )
    assert main(["erc"]) == 0
    out = capsys.readouterr().out
    assert "PASS: G-Lib placed=3 selected=3 local=0 variants=3" in out
    assert "PASS: G3 wired_pins=12 erc_errors=0" in out
    assert f"schematic_sha256={hashes['schematic_sha256']}" in out


def test_schematic_relayout_writes_copperhead_candidate_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    _declare_local_j9(root)
    assert main(["schematic", "relayout"]) == 0
    assert "board=synth_board" in capsys.readouterr().out
    candidate = root / "boards" / "synth_board" / "output" / "copperhead"
    assert (candidate / "kicad" / "copperhead.kicad_sch").is_file()
    assert (candidate / "svg" / "copperhead.svg").is_file()
    assert "drafted:" in (candidate / "copperhead_report.md").read_text(encoding="utf-8")
    assert (candidate / "hashes.json").is_file()


def test_schematic_promote_replaces_schematic_with_a_copperhead_export(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    _declare_local_j9(root)
    assert main(["schematic", "promote"]) == 0
    assert "svg=boards/synth_board/design/schematic.svg" in capsys.readouterr().out
    schematic = (root / "boards" / "synth_board" / "design" / "schematic.kicad_sch").read_text(
        encoding="utf-8"
    )
    assert '(generator "copperhead-draft")' in schematic


def test_schematic_rejects_removed_schematizer_options(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _workspace(tmp_path, monkeypatch)
    for arguments in (
        ["schematic", "relayout", "--tries", "5"],
        ["schematic", "relayout", "--preset", "compact"],
        ["schematic", "promote", "--seed", "7"],
    ):
        with pytest.raises(SystemExit) as error:
            main(arguments)
        assert error.value.code == 2


@pytest.mark.parametrize(
    ("argv", "gate", "check_attr", "error_attr", "lines_attr"),
    [
        (["bom", "check"], "G2", "check_bom_board", "BomError", "_bom_lines"),
        (["erc"], "G3", "check_schematic_board", "SchematicError", "_erc_lines"),
        (["sim"], "G4", "check_simulation_board", "SimulationError", "_sim_lines"),
        (["parity"], "G-Parity", "check_parity_board", "ParityError", "_parity_lines"),
        (["drc"], "G5", "check_layout_board", "G5Error", "_drc_lines"),
        (["gerbers"], "G6", "check_fabrication_board", "FabricationError", "_gerbers_lines"),
        (["gcode"], "G7", "check_cam_board", "CamError", "_gcode_lines"),
    ],
)
def test_gate_wrappers_record_pass_and_fail(
    argv: list[str],
    gate: str,
    check_attr: str,
    error_attr: str,
    lines_attr: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import harness.cli.main as cli
    from harness.gates.ledger import load_entries

    root = _workspace(tmp_path, monkeypatch)
    monkeypatch.setattr(cli, check_attr, lambda _root, _context: object())
    monkeypatch.setattr(cli, lines_attr, lambda _root, _result: (f"PASS: {gate} fake",))
    assert main(argv) == 0
    out = capsys.readouterr().out
    assert f"PASS: {gate} fake" in out
    entries = load_entries(root / "boards" / "synth_board")
    assert entries[-1].gate == gate
    assert entries[-1].verdict == "PASS"

    error_type = getattr(cli, error_attr)

    def _boom(_root: Path, _context: object) -> object:
        raise error_type("boom")

    monkeypatch.setattr(cli, check_attr, _boom)
    assert main(argv) == 1
    assert "FAIL: boom" in capsys.readouterr().err
    entries = load_entries(root / "boards" / "synth_board")
    assert entries[-1].gate == gate
    assert entries[-1].verdict == "FAIL"


_PLACEMENT = """schema_version: 1
board_size_mm: [20, 20]
edge_clearance_mm: 0.5
courtyard_clearance_mm: 0.2
grid_mm: 1.0
hard_rules: []
anchors: {}
mounting_holes: {radius_mm: 1.0, positions: []}
zones: {all: [0, 0, 20, 20]}
groups: {}
orientations:
  C1: 0
loop:
  max_variants: 1
  attempts_per_variant: 1
  passes: [5]
  selections: [sequential]
  max_runtime_s: 60
  threads: 1
"""


def _layout_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = _workspace(tmp_path, monkeypatch)
    path = root / "boards" / "synth_board" / "design" / "placement.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_PLACEMENT, encoding="utf-8")
    return root


def test_layout_orient_apply_writes_orientations(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import types

    import harness.cli.main as cli

    root = _layout_workspace(tmp_path, monkeypatch)
    result = types.SimpleNamespace(
        baseline_vias=3,
        best_vias=1,
        routes_used=2,
        stopping_reason="exhausted",
        rotations={"C1": 180.0},
        decisions=[],
        best_board=None,
    )
    monkeypatch.setattr(cli, "optimize_board", lambda *args, **kwargs: result)
    assert main(["layout", "orient", "--apply"]) == 0
    out = capsys.readouterr().out
    assert "APPLIED: design/placement.yaml" in out
    assert "--- a/design/placement.yaml" in out
    path = root / "boards" / "synth_board" / "design" / "placement.yaml"
    assert "orientations:\n  C1: 180\n" in path.read_text(encoding="utf-8")


def test_layout_orient_exhaustive_apply_needs_a_clean_candidate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import types

    import harness.cli.main as cli

    root = _layout_workspace(tmp_path, monkeypatch)
    path = root / "boards" / "synth_board" / "design" / "placement.yaml"
    before = path.read_text(encoding="utf-8")
    result = types.SimpleNamespace(
        routes_used=0, stopping_reason="no_clean", best=None, candidates=[]
    )
    monkeypatch.setattr(cli, "exhaustive_board", lambda *args, **kwargs: result)
    assert main(["layout", "orient-exhaustive", "--refs", "C1", "--apply"]) == 0
    assert "no clean candidate" in capsys.readouterr().out
    assert path.read_text(encoding="utf-8") == before


def test_layout_orient_exhaustive_apply_uses_best_clean(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import types

    import harness.cli.main as cli

    root = _layout_workspace(tmp_path, monkeypatch)
    score = types.SimpleNamespace(vias=0, tracks_on_bcu=0, length_mm=1.0, clean=True, board=None)
    best = types.SimpleNamespace(label="C1_180", rotations={"C1": 180.0}, score=score)
    result = types.SimpleNamespace(
        routes_used=1, stopping_reason="exhausted", best=best, candidates=[best]
    )
    monkeypatch.setattr(cli, "exhaustive_board", lambda *args, **kwargs: result)
    assert main(["layout", "orient-exhaustive", "--refs", "C1", "--apply"]) == 0
    out = capsys.readouterr().out
    assert "APPLIED: design/placement.yaml" in out
    path = root / "boards" / "synth_board" / "design" / "placement.yaml"
    assert "orientations:\n  C1: 180\n" in path.read_text(encoding="utf-8")
