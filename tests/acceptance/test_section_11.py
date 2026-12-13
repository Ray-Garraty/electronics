from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml

from harness.cli.main import main
from harness.gates.bom import BomError
from harness.gates.decisions import require_approval
from harness.gates.handoff import POSTMORTEM_PATH, RUNBOOK_PATH
from harness.gates.invariants import InvariantsError
from harness.gates.layout_gate import G5Error
from harness.gates.ledger import load_entries
from harness.gates.machine import check_g0
from harness.gates.parity import ParityError
from harness.resolve.board_create import create_board
from harness.resolve.context import Context, resolve_context
from harness.stages.bom import check_board as check_bom_board
from harness.stages.cam import check_board as check_cam_board
from harness.stages.fabrication import check_board as check_fabrication_board
from harness.stages.handoff import check_board as check_handoff_board
from harness.stages.invariants import check_board as check_invariants_board
from harness.stages.invariants import render_board
from harness.stages.layout import check_board as check_layout_board
from harness.stages.machine import derive_board
from harness.stages.parity import check_board as check_parity_board
from harness.stages.schematic import check_board as check_schematic_board
from harness.stages.simulation import check_board as check_simulation_board

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
INVARIANTS_FIXTURES = Path(__file__).parents[1] / "fixtures" / "invariants"
REPO_ROOT = Path(__file__).parents[2]
BOARD = Path("boards") / "synth_board"
BOARD_B = Path("boards") / "synth_board_b"
_HASH = re.compile(r"([a-z0-9_]+_sha256)=([0-9a-f]{64})")
_FENCE = re.compile(r"```yaml\n.*?```\n?", re.DOTALL)

SELECTED = (
    "ref,variant,block,vendor,sku,price_rub,stock,rationale\n"
    "U1,synth_opamp,amp,chipdip,SKU1,100,10,low offset\n"
    "R4,synth_resistor,passive,chipdip,SKU4,10,20,precision\n"
    "J1,synth_header,conn,chipdip,SKU3,50,20,standard header\n"
)
CANDIDATES = (
    "block,variant,vendor,sku,price_rub,stock,rationale\n"
    "amp,synth_opamp,chipdip,SKU1,100,10,low offset\n"
    "amp,synth_opamp_alt,chipdip,SKU2,120,5,alternative\n"
    "passive,synth_resistor,chipdip,SKU4,10,20,precision\n"
    "passive,synth_resistor_alt,chipdip,SKU5,12,8,alternative\n"
    "conn,synth_header,chipdip,SKU3,50,20,standard\n"
    "conn,synth_header_alt,chipdip,SKU6,55,10,alternative\n"
)
NOTES = "Synthetic sourcing notes for the acceptance suite.\n"


@dataclass(frozen=True)
class Pipeline:
    root: Path
    context: Context
    results: dict[str, object]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _track(root: Path) -> None:
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)


def _append_decision(root: Path, board: Path, gate: str, hashes: dict[str, str]) -> None:
    path = root / board / "spec" / "decisions.md"
    existing = path.read_text(encoding="utf-8") if path.is_file() else "# Decision log\n"
    lines = [
        "",
        "```yaml",
        f"gate: {gate}",
        "approved: true",
        "date: 2026-12-06",
        "actor: operator",
        f"rationale: Acceptance run approved {gate}.",
    ]
    lines.extend(f'{name}: "{value}"' for name, value in hashes.items())
    lines.append("```")
    lines.append("")
    _write(path, existing + "\n".join(lines))


def _drop_gate(text: str, gate: str) -> str:
    def replace(match: re.Match[str]) -> str:
        block = match.group(0)
        return "" if f"gate: {gate}" in block else block

    return _FENCE.sub(replace, text)


def _gate_with_approval(
    root: Path,
    board: Path,
    gate: str,
    run: object,
) -> object:
    call = run
    assert callable(call)
    try:
        return call()
    except Exception as exc:
        message = str(exc)
        if f"no {gate} approval" not in message:
            raise
        hashes = dict(_HASH.findall(message))
        assert hashes, message
        _append_decision(root, board, gate, hashes)
        return call()


def _write_bom(root: Path, board: Path) -> None:
    _write(root / board / "bom" / "selected.csv", SELECTED)
    _write(root / board / "bom" / "candidates.csv", CANDIDATES)
    _write(root / board / "bom" / "sourcing_notes.md", NOTES)


def _run_pipeline(root: Path, context: Context) -> Pipeline:
    board = Path("boards") / context.board_id
    derive_board(root, context)
    render_board(root, context)
    results: dict[str, object] = {}
    results["G0"] = check_g0(
        root,
        context.board_id,
        context.machine,
        context.cam_overrides,
        context.root,
    )
    results["G1"] = _gate_with_approval(
        root, board, "G1", lambda: check_invariants_board(root, context)
    )
    results["G2"] = _gate_with_approval(root, board, "G2", lambda: check_bom_board(root, context))
    results["G3"] = _gate_with_approval(
        root, board, "G3", lambda: check_schematic_board(root, context)
    )
    results["G4"] = _gate_with_approval(
        root, board, "G4", lambda: check_simulation_board(root, context)
    )
    results["G-Parity"] = check_parity_board(root, context)
    results["G5"] = _gate_with_approval(
        root, board, "G5", lambda: check_layout_board(root, context)
    )
    results["G6"] = check_fabrication_board(root, context)
    results["G7"] = check_cam_board(root, context)
    results["G8"] = _gate_with_approval(
        root, board, "G8", lambda: check_handoff_board(root, context)
    )
    return Pipeline(root=root, context=context, results=results)


def _workspace(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    shutil.copytree(REPO_ROOT / "lib" / "gcode", root / "lib" / "gcode")
    shutil.copy2(REPO_ROOT / ".gitignore", root / ".gitignore")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    _write_bom(root, BOARD)
    _track(root)
    return root


def _copy_into(dst: Path, src: Path) -> None:
    for name in (
        "spec/ts.md",
        "spec/parsed.json",
        "spec/invariants.yaml",
        "spec/decisions.md",
        "design/schematic.kicad_sch",
        "design/schematic_layout.yaml",
        "design/board.kicad_pcb",
        "design/board.kicad_pro",
        "reports/erc_report.md",
        "reports/drc_report.md",
        "reports/parity_report.md",
        "reports/postmortem.md",
        "sim/testbench.sp",
    ):
        _write(dst / name, (src / name).read_text(encoding="utf-8"))
    models = src / "sim" / "models"
    if models.is_dir():
        shutil.copytree(models, dst / "sim" / "models", dirs_exist_ok=True)


def _prepare_two_boards(root: Path) -> tuple[Pipeline, Pipeline]:
    first = _run_pipeline(root, resolve_context(root, "synth_board", {}))
    create_board(root, "synth_board_b", "synth_mill")
    source = root / BOARD
    target = root / BOARD_B
    _copy_into(target, source)
    decisions = target / "spec" / "decisions.md"
    _write(decisions, _drop_gate(decisions.read_text(encoding="utf-8"), "G8"))
    _write_bom(root, BOARD_B)
    _track(root)
    second = _run_pipeline(root, resolve_context(root, "synth_board_b", {}))
    return first, second


@pytest.fixture(scope="module")
def two_boards(tmp_path_factory: pytest.TempPathFactory) -> tuple[Pipeline, Pipeline]:
    root = tmp_path_factory.mktemp("acceptance") / "repo"
    shutil.copytree(FIXTURE, root)
    shutil.copytree(REPO_ROOT / "lib" / "gcode", root / "lib" / "gcode")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    _write_bom(root, BOARD)
    _track(root)
    return _prepare_two_boards(root)


def _clone(root: Path, tmp_path: Path) -> Path:
    target = tmp_path / "clone"
    shutil.copytree(root, target)
    return target


def _harness_digest() -> str:
    digest = hashlib.sha256()
    for path in sorted((REPO_ROOT / "harness").rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        digest.update(path.relative_to(REPO_ROOT).as_posix().encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()


def test_item_01_g0_derives_and_fits(two_boards: tuple[Pipeline, Pipeline]) -> None:
    first, _ = two_boards
    derived = (first.root / BOARD / "design" / "machine_constraints.json").read_text(
        encoding="utf-8"
    )
    payload = json.loads(derived)
    assert payload["board"] == "synth_board"
    assert first.results["G0"].constraints_sha256 == payload["constraints_sha256"]


def test_item_02_g1_is_hash_bound(two_boards: tuple[Pipeline, Pipeline]) -> None:
    first, _ = two_boards
    decision = require_approval(
        first.root / BOARD,
        "G1",
        {
            "invariants_sha256": _sha256(first.root / BOARD / "spec" / "invariants.yaml"),
            "invariants_md_sha256": _sha256(first.root / BOARD / "spec" / "invariants.md"),
        },
        "acceptance",
    )
    assert decision.approved


def test_item_03_bom_is_approved_and_feasible(two_boards: tuple[Pipeline, Pipeline]) -> None:
    first, _ = two_boards
    result = first.results["G2"]
    assert result.approval.approved
    assert {row.variant for row in result.selected} == {
        "synth_opamp",
        "synth_resistor",
        "synth_header",
    }


def test_item_03_rejects_infeasible_package(
    two_boards: tuple[Pipeline, Pipeline], tmp_path: Path
) -> None:
    first, _ = two_boards
    root = _clone(first.root, tmp_path)
    path = root / "lib" / "components" / "synth_opamp" / "synth_opamp.yaml"
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    geometry = document["package_geometry"]
    assert isinstance(geometry, dict)
    geometry["pin_pitch_mm"] = 0.5
    geometry["pad_width_mm"] = 0.3
    _write(path, yaml.safe_dump(document, sort_keys=False))
    context = resolve_context(root, "synth_board", {})
    with pytest.raises(BomError, match="pin gap"):
        check_bom_board(root, context)


def test_item_04_schematic_erc_sim_and_approval(
    two_boards: tuple[Pipeline, Pipeline],
) -> None:
    first, _ = two_boards
    g3 = first.results["G3"]
    g4 = first.results["G4"]
    assert not g3.erc.errors
    assert all(metric.passed for metric in g4.results)
    assert g3.approval.approved


def test_item_05_parity_drc_and_constraints(two_boards: tuple[Pipeline, Pipeline]) -> None:
    first, _ = two_boards
    parity = first.results["G-Parity"]
    g5 = first.results["G5"]
    g0 = json.loads(
        (first.root / BOARD / "design" / "machine_constraints.json").read_text(encoding="utf-8")
    )
    assert parity.refs == 3
    assert g5.approval.approved
    assert g5.constraints_sha256 == g0["constraints_sha256"]


def test_item_06_process_layer_set(two_boards: tuple[Pipeline, Pipeline]) -> None:
    first, _ = two_boards
    g6 = first.results["G6"]
    assert {layer.layer.function for layer in g6.layers} == {"copper", "outline"}
    assert g6.drill.tools
    assert (first.root / BOARD / "fabrication" / "drill").is_dir()


def test_item_07_grbl_gcode_matches_g5(two_boards: tuple[Pipeline, Pipeline]) -> None:
    first, _ = two_boards
    g7 = first.results["G7"]
    g5 = first.results["G5"]
    assert g7.constraints_sha256 == g5.constraints_sha256
    for lint in (g7.isolation, *(artifact.lint for artifact in g7.drills), g7.outline):
        assert "G81" not in lint.codes
        assert "G91.1" not in lint.codes


def test_item_08_runbook_is_actionable(two_boards: tuple[Pipeline, Pipeline]) -> None:
    first, _ = two_boards
    runbook = (first.root / BOARD / RUNBOOK_PATH).read_text(encoding="utf-8")
    for heading in (
        "## 2. Обнуление",
        "## 3. Карта высот",
        "## 4. Порядок файлов и смена инструмента",
        "## 8. Откат",
    ):
        assert heading in runbook
    assert (first.root / BOARD / POSTMORTEM_PATH).is_file()


def test_item_09_board_switch_has_no_harness_diff(
    two_boards: tuple[Pipeline, Pipeline],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    before = _harness_digest()
    first, second = two_boards
    assert first.context.board_id != second.context.board_id
    assert first.context.root != second.context.root
    assert first.results["G8"] is not None
    assert second.results["G8"] is not None
    monkeypatch.chdir(first.root)
    assert main(["invariants", "check", "--board", "synth_board"]) == 0
    assert main(["invariants", "check", "--board", "synth_board_b"]) == 0
    capsys.readouterr()
    assert load_entries(first.root / BOARD)
    assert load_entries(second.root / BOARD)
    assert _harness_digest() == before


def test_item_10_regenerate_recreates_ignored_artifacts(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    pipeline = _run_pipeline(root, resolve_context(root, "synth_board", {}))
    assert pipeline.results["G8"] is not None
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(
        ["git", "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "baseline"],
        cwd=root,
        check=True,
    )
    board = root / BOARD
    ignored = _ignored_files(root, board)
    assert ignored
    for path in ignored:
        path.unlink()
    outside = _outside_snapshot(root)
    original = Path.cwd()
    try:
        import os

        os.chdir(root)
        assert main(["regenerate", "--board", "synth_board"]) == 0
    finally:
        os.chdir(original)
    for relative in ignored:
        assert (board / relative).is_file(), relative
    assert _runbook_gate_passes(root)
    assert _outside_snapshot(root) == outside


def _ignored_files(root: Path, board: Path) -> list[Path]:
    result = subprocess.run(
        ["git", "check-ignore", "--stdin"],
        cwd=root,
        input="\n".join(
            path.relative_to(root).as_posix()
            for path in board.rglob("*")
            if path.is_file() and path.name != "gates.jsonl"
        ),
        capture_output=True,
        text=True,
        check=False,
    )
    return [root / name for name in result.stdout.splitlines() if name]


def _outside_snapshot(root: Path) -> dict[str, str]:
    snapshot: dict[str, str] = {}
    board = (root / BOARD).resolve()
    for path in root.rglob("*"):
        if not path.is_file() or ".git" in path.parts:
            continue
        resolved = path.resolve()
        if board in resolved.parents or resolved == board:
            continue
        snapshot[path.relative_to(root).as_posix()] = _sha256(path)
    return snapshot


def _runbook_gate_passes(root: Path) -> bool:
    context = resolve_context(root, "synth_board", {})
    return check_handoff_board(root, context) is not None


def test_item_11_new_board_is_data_only(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    before = _harness_digest()
    create_board(root, "data_only", "synth_mill")
    context = resolve_context(root, "data_only", {})
    assert context.board_id == "data_only"
    assert _harness_digest() == before


def test_item_12_g_lib_identity(two_boards: tuple[Pipeline, Pipeline]) -> None:
    first, _ = two_boards
    glib = first.results["G3"].glib
    assert glib.placed == glib.selected
    assert glib.local == 0


def test_item_13_single_machine_owner(two_boards: tuple[Pipeline, Pipeline]) -> None:
    first, _ = two_boards
    assert first.context.machine == "synth_mill"
    with pytest.raises(SystemExit):
        main(["drc", "--machine", "synth_mill"])


def test_item_14_invariants_are_yaml_only(two_boards: tuple[Pipeline, Pipeline]) -> None:
    first, _ = two_boards
    g1 = first.results["G1"]
    g3 = first.results["G3"]
    g5 = first.results["G5"]
    assert len(g1.invariants.items) == 5
    assert g3.invariants_evaluated >= 1
    assert g5.layout_invariants_evaluated >= 1


def test_item_15_swapped_pin_fails_parity_before_bench(
    two_boards: tuple[Pipeline, Pipeline], tmp_path: Path
) -> None:
    first, _ = two_boards
    root = _clone(first.root, tmp_path)
    path = root / BOARD / "design" / "board.kicad_pcb"
    text = path.read_text(encoding="utf-8")
    marker = '(footprint "local:SOT-23-5"'
    head, tail = text.split(marker, 1)
    tail = tail.replace('(net 4 "INM")', '(net 5 "OUT")', 1)
    _write(path, head + marker + tail)
    context = resolve_context(root, "synth_board", {})
    with pytest.raises(ParityError, match="pad-to-net partition differs"):
        check_parity_board(root, context)


def test_item_16_lowered_netclass_fails_g5(
    two_boards: tuple[Pipeline, Pipeline], tmp_path: Path
) -> None:
    first, _ = two_boards
    root = _clone(first.root, tmp_path)
    path = root / BOARD / "design" / "board.kicad_pro"
    document = json.loads(path.read_text(encoding="utf-8"))
    document["net_settings"]["classes"][0]["clearance"] = 0.1
    _write(path, json.dumps(document, indent=2) + "\n")
    context = resolve_context(root, "synth_board", {})
    with pytest.raises(G5Error, match=r"netclass 'Default'.*clearance"):
        check_layout_board(root, context)


def test_item_17_typed_invariants_reject_bad_target_and_params(
    two_boards: tuple[Pipeline, Pipeline], tmp_path: Path
) -> None:
    first, _ = two_boards
    for fixture in ("net_membership_mixed_target.yaml", "component_on_net_missing_param.yaml"):
        root = _clone(first.root, tmp_path / fixture.removesuffix(".yaml"))
        path = root / BOARD / "spec" / "invariants.yaml"
        _write(path, (INVARIANTS_FIXTURES / fixture).read_text(encoding="utf-8"))
        with pytest.raises(InvariantsError):
            check_invariants_board(root, resolve_context(root, "synth_board", {}))
