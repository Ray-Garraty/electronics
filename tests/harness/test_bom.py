from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from harness.gates.bom import BomError, check_g2
from harness.resolve.context import Context, resolve_context

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
BOARD = Path("boards") / "synth_board"
SELECTED = BOARD / "bom" / "selected.csv"
CANDIDATES = BOARD / "bom" / "candidates.csv"
NOTES = BOARD / "bom" / "sourcing_notes.md"
DECISIONS = BOARD / "spec" / "decisions.md"

DEFAULT_SELECTED = "ref,variant,rationale\nU1,synth_opamp,low offset\n"
DEFAULT_CANDIDATES = (
    "block,variant,vendor,sku,price_rub,stock,rationale\n"
    "amp,synth_opamp,chipdip,SKU1,100,10,low offset\n"
    "amp,synth_opamp_alt,chipdip,SKU2,120,5,alternative\n"
)
DEFAULT_NOTES = "Synthetic sourcing notes.\n"


def _root(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    return root


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _write_bom(
    root: Path,
    *,
    selected: str | None = DEFAULT_SELECTED,
    candidates: str | None = DEFAULT_CANDIDATES,
    notes: str | None = DEFAULT_NOTES,
) -> None:
    for path, text in (
        (root / SELECTED, selected),
        (root / CANDIDATES, candidates),
        (root / NOTES, notes),
    ):
        if text is None:
            path.unlink(missing_ok=True)
        else:
            _write(path, text)


def _track(root: Path) -> None:
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _approve(root: Path) -> None:
    _write(
        root / DECISIONS,
        "# Decision log\n\n"
        "```yaml\n"
        "gate: G2\n"
        "approved: true\n"
        "date: 2026-12-06\n"
        "actor: operator\n"
        "rationale: Approved the selected BOM.\n"
        f"selected_sha256: {_sha256(root / SELECTED)}\n"
        f"candidates_sha256: {_sha256(root / CANDIDATES)}\n"
        "```\n",
    )


def _context(root: Path) -> Context:
    return resolve_context(root, "synth_board", {})


def _check(root: Path):
    context = _context(root)
    return check_g2(
        root,
        context.root,
        context.board_id,
        context.machine,
        context.cam_overrides,
    )


def _variant_document(root: Path, variant_id: str) -> dict[str, object]:
    path = root / "lib" / "components" / variant_id / f"{variant_id}.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(raw, dict)
    return raw


def _write_variant(root: Path, variant_id: str, document: dict[str, object]) -> None:
    path = root / "lib" / "components" / variant_id / f"{variant_id}.yaml"
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def test_g2_passes_with_feasible_catalog_and_approval(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_bom(root)
    _track(root)
    _approve(root)
    result = _check(root)
    assert len(result.selected) == 1
    assert len(result.candidates) == 2
    assert set(result.variants) == {"synth_opamp", "synth_opamp_alt"}
    assert result.approval.actor == "operator"
    row = result.selected[0]
    assert (row.block, row.vendor, row.sku) == ("amp", "chipdip", "SKU1")
    assert (row.price_rub, row.stock, row.rationale) == (100.0, 10, "low offset")


def test_pin_gap_below_isolation_diameter_fails(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_bom(root)
    document = _variant_document(root, "synth_opamp")
    geometry = document["package_geometry"]
    assert isinstance(geometry, dict)
    geometry["pin_pitch_mm"] = 0.5
    geometry["pad_width_mm"] = 0.3
    _write_variant(root, "synth_opamp", document)
    with pytest.raises(BomError, match="pin gap"):
        _check(root)


def test_drill_not_in_machine_inventory_fails(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_bom(
        root,
        selected=("ref,variant,rationale\nJ1,synth_header,standard header\n"),
        candidates=(
            "block,variant,vendor,sku,price_rub,stock,rationale\n"
            "conn,synth_header,chipdip,SKU3,50,20,standard header\n"
            "conn,synth_opamp,chipdip,SKU1,100,10,alternative\n"
        ),
    )
    document = _variant_document(root, "synth_header")
    geometry = document["package_geometry"]
    assert isinstance(geometry, dict)
    geometry["pad_diameter_mm"] = 1.9
    geometry["drill_diameter_mm"] = 0.9
    _write_variant(root, "synth_header", document)
    with pytest.raises(BomError, match="machine profile has"):
        _check(root)


def test_annular_ring_below_limit_fails(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_bom(
        root,
        selected=("ref,variant,rationale\nJ1,synth_header,standard header\n"),
        candidates=(
            "block,variant,vendor,sku,price_rub,stock,rationale\n"
            "conn,synth_header,chipdip,SKU3,50,20,standard header\n"
            "conn,synth_opamp,chipdip,SKU1,100,10,alternative\n"
        ),
    )
    document = _variant_document(root, "synth_header")
    geometry = document["package_geometry"]
    assert isinstance(geometry, dict)
    geometry["pad_diameter_mm"] = 0.9
    _write_variant(root, "synth_header", document)
    with pytest.raises(BomError, match="annular ring"):
        _check(root)


def test_package_envelope_must_fit_stock(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_bom(root)
    document = _variant_document(root, "synth_opamp")
    geometry = document["package_geometry"]
    assert isinstance(geometry, dict)
    geometry["envelope_mm"] = [200, 200]
    _write_variant(root, "synth_opamp", document)
    with pytest.raises(BomError, match="does not fit stock"):
        _check(root)


def test_missing_stock_fails(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_bom(
        root,
        selected=("ref,variant,rationale\nU1,synth_opamp,low offset\n"),
        candidates=(
            "block,variant,vendor,sku,price_rub,stock,rationale\n"
            "amp,synth_opamp,chipdip,SKU1,100,0,low offset\n"
            "amp,synth_opamp_alt,chipdip,SKU2,120,5,alternative\n"
        ),
    )
    with pytest.raises(BomError, match="has no stock"):
        _check(root)


def test_block_requires_two_candidate_variants(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_bom(
        root,
        candidates=(
            "block,variant,vendor,sku,price_rub,stock,rationale\n"
            "amp,synth_opamp,chipdip,SKU1,100,10,low offset\n"
        ),
    )
    with pytest.raises(BomError, match="propose at least two"):
        _check(root)


def test_selected_variant_must_be_a_candidate(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_bom(
        root,
        selected=("ref,variant,rationale\nU1,synth_opamp_alt,alternative\n"),
        candidates=(
            "block,variant,vendor,sku,price_rub,stock,rationale\n"
            "amp,synth_opamp,chipdip,SKU1,100,10,low offset\n"
            "amp,synth_header,chipdip,SKU3,50,20,alternative\n"
        ),
    )
    with pytest.raises(BomError, match="not among the candidates"):
        _check(root)


def test_missing_candidate_catalog_variant_fails(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_bom(
        root,
        candidates=(
            "block,variant,vendor,sku,price_rub,stock,rationale\n"
            "amp,synth_opamp,chipdip,SKU1,100,10,low offset\n"
            "amp,missing_variant,chipdip,SKU2,120,5,alternative\n"
        ),
    )
    with pytest.raises(BomError, match="missing"):
        _check(root)


def test_missing_datasheet_fails(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_bom(root)
    _track(root)
    datasheet = root / "lib" / "components" / "synth_opamp" / "datasheets" / "doc.page.png"
    datasheet.unlink()
    _track(root)
    with pytest.raises(BomError, match="datasheet provenance failed"):
        _check(root)


def test_missing_approval_fails(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_bom(root)
    _track(root)
    with pytest.raises(BomError, match="no G2 approval"):
        _check(root)


def test_changed_bom_invalidates_approval(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_bom(root)
    _track(root)
    _approve(root)
    _write(
        root / SELECTED,
        DEFAULT_SELECTED.replace("low offset", "lower offset"),
    )
    with pytest.raises(BomError, match="differs from the G2-approved"):
        _check(root)


def test_missing_sourcing_notes_fails(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_bom(root, notes=None)
    with pytest.raises(BomError, match=r"sourcing_notes\.md is missing"):
        _check(root)


def test_missing_candidates_file_fails(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_bom(root, candidates=None)
    with pytest.raises(BomError, match=r"candidates\.csv is missing"):
        _check(root)


def test_missing_selected_file_fails(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_bom(root, selected=None)
    with pytest.raises(BomError, match=r"selected\.csv is missing"):
        _check(root)


def test_selected_csv_keeps_only_selection_columns(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_bom(root)
    with pytest.raises(BomError, match="requires columns ref, variant, rationale"):
        _write_bom(
            root,
            selected=(
                "ref,variant,block,vendor,sku,price_rub,stock,rationale\n"
                "U1,synth_opamp,amp,chipdip,SKU1,100,10,low offset\n"
            ),
        )
        _check(root)


def test_duplicate_candidate_pair_fails(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_bom(
        root,
        candidates=(
            "block,variant,vendor,sku,price_rub,stock,rationale\n"
            "amp,synth_opamp,chipdip,SKU1,100,10,low offset\n"
            "amp,synth_opamp,other,SKU9,110,10,duplicate\n"
            "amp,synth_opamp_alt,chipdip,SKU2,120,5,alternative\n"
        ),
    )
    with pytest.raises(BomError, match="repeats candidate pair"):
        _check(root)


def test_g0_failure_is_reported_as_g2(tmp_path: Path) -> None:
    root = _root(tmp_path)
    _write_bom(root)
    parsed = root / BOARD / "spec" / "parsed.json"
    parsed.write_text('{"schema_version": 1, "board_envelope_mm": [200, 300]}\n', encoding="utf-8")
    with pytest.raises(BomError, match="does not fit stock"):
        _check(root)
