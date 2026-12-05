from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

from harness.gates.invariants import (
    InvariantsError,
    check_g1,
    render_board,
    require_g1_approval,
    validate_invariants,
)

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
NEGATIVE = Path(__file__).parents[1] / "fixtures" / "invariants"
BOARD = Path("boards") / "synth_board"
INVARIANTS = BOARD / "spec" / "invariants.yaml"
TS = BOARD / "spec" / "ts.md"
DECISIONS = BOARD / "spec" / "decisions.md"


def _root(tmp_path: Path) -> Path:
    target = tmp_path / "repo"
    shutil.copytree(FIXTURE, target)
    return target


def _approval_text(rendered) -> str:
    return (
        "# Decision log\n\n"
        "```yaml\n"
        "gate: G1\n"
        "approved: true\n"
        "date: 2026-12-06\n"
        "actor: operator\n"
        "rationale: Approved the rendered invariant checklist.\n"
        f"invariants_sha256: {rendered.invariants_sha256}\n"
        f"invariants_md_sha256: {rendered.invariants_md_sha256}\n"
        "```\n"
    )


def _render_and_approve(root: Path):
    rendered = render_board(root / BOARD)
    (root / DECISIONS).write_text(_approval_text(rendered), encoding="utf-8")
    return rendered


def test_render_is_deterministic_and_covers_every_checker(tmp_path: Path) -> None:
    root = _root(tmp_path)
    first = render_board(root / BOARD)
    first_text = first.markdown_path.read_text(encoding="utf-8")
    second = render_board(root / BOARD)
    assert second.markdown_path.read_text(encoding="utf-8") == first_text
    assert second.invariants_sha256 == first.invariants_sha256
    assert second.invariants_md_sha256 == first.invariants_md_sha256
    for name in (
        "net_membership",
        "component_on_net",
        "single_tie_point",
        "geometry_ring",
        "net_isolation",
    ):
        assert name in first_text
    assert "Generated from `spec/invariants.yaml`" in first_text


def test_g1_passes_after_render_and_approval(tmp_path: Path) -> None:
    root = _root(tmp_path)
    rendered = _render_and_approve(root)
    result = check_g1(root / BOARD)
    assert len(result.invariants.items) == 5
    assert result.invariants_sha256 == rendered.invariants_sha256
    assert result.invariants_md_sha256 == rendered.invariants_md_sha256
    assert result.approval.actor == "operator"


def test_g1_requires_rendered_markdown(tmp_path: Path) -> None:
    root = _root(tmp_path)
    render_board(root / BOARD)
    (root / BOARD / "spec" / "invariants.md").unlink()
    with pytest.raises(InvariantsError, match="run pcb invariants render"):
        check_g1(root / BOARD)


def test_g1_rejects_stale_markdown(tmp_path: Path) -> None:
    root = _root(tmp_path)
    render_board(root / BOARD)
    markdown = root / BOARD / "spec" / "invariants.md"
    markdown.write_text(markdown.read_text(encoding="utf-8") + "stale\n", encoding="utf-8")
    with pytest.raises(InvariantsError, match="does not match"):
        check_g1(root / BOARD)


def test_g1_requires_approval(tmp_path: Path) -> None:
    root = _root(tmp_path)
    render_board(root / BOARD)
    with pytest.raises(InvariantsError, match="no G1 approval"):
        check_g1(root / BOARD)


def test_g1_rejects_unsupported_schema_version(tmp_path: Path) -> None:
    root = _root(tmp_path)
    path = root / INVARIANTS
    path.write_text(
        path.read_text(encoding="utf-8").replace("schema_version: 1", "schema_version: 2"),
        encoding="utf-8",
    )
    with pytest.raises(InvariantsError, match="unsupported schema_version"):
        check_g1(root / BOARD)


def test_g1_rejects_unknown_checker(tmp_path: Path) -> None:
    root = _root(tmp_path)
    path = root / INVARIANTS
    path.write_text(
        path.read_text(encoding="utf-8").replace("check: net_membership", "check: no_such_check"),
        encoding="utf-8",
    )
    with pytest.raises(InvariantsError, match="not a registered generic checker"):
        check_g1(root / BOARD)


def test_g1_rejects_duplicate_ids(tmp_path: Path) -> None:
    root = _root(tmp_path)
    path = root / INVARIANTS
    path.write_text(
        path.read_text(encoding="utf-8").replace("id: INV-002", "id: INV-001"),
        encoding="utf-8",
    )
    with pytest.raises(InvariantsError, match="repeated"):
        check_g1(root / BOARD)


def test_g1_rejects_unknown_ts_clause(tmp_path: Path) -> None:
    root = _root(tmp_path)
    path = root / INVARIANTS
    path.write_text(
        path.read_text(encoding="utf-8").replace('ts_clause: "TS §1.1"', 'ts_clause: "TS §9.9"'),
        encoding="utf-8",
    )
    with pytest.raises(InvariantsError, match="no such clause heading"):
        check_g1(root / BOARD)


def test_g1_rejects_missing_ts_file(tmp_path: Path) -> None:
    root = _root(tmp_path)
    (root / TS).unlink()
    with pytest.raises(InvariantsError, match="technical specification"):
        check_g1(root / BOARD)


@pytest.mark.parametrize(
    ("fixture", "message"),
    [
        ("net_membership_mixed_target.yaml", "does not match checker 'net_membership'"),
        ("component_on_net_missing_param.yaml", "does not match checker 'component_on_net'"),
        ("single_tie_point_bad_target.yaml", "does not match checker 'single_tie_point'"),
        ("geometry_ring_bad_param.yaml", "does not match checker 'geometry_ring'"),
        ("net_isolation_too_few_nets.yaml", "does not match checker 'net_isolation'"),
    ],
)
def test_one_negative_fixture_per_checker(fixture: str, message: str, tmp_path: Path) -> None:
    root = _root(tmp_path)
    document = yaml.safe_load((NEGATIVE / fixture).read_text(encoding="utf-8"))
    ts_text = (root / TS).read_text(encoding="utf-8")
    with pytest.raises(InvariantsError, match=message):
        validate_invariants(document, ts_text)


def test_unknown_param_is_rejected_without_defaults(tmp_path: Path) -> None:
    root = _root(tmp_path)
    path = root / INVARIANTS
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            "      allow_extra: true\n",
            "      allow_extra: true\n      implicit_default: true\n",
        ),
        encoding="utf-8",
    )
    with pytest.raises(InvariantsError, match="does not match checker 'net_membership'"):
        check_g1(root / BOARD)


def test_approval_missing_field_is_rejected(tmp_path: Path) -> None:
    root = _root(tmp_path)
    rendered = render_board(root / BOARD)
    text = _approval_text(rendered).replace(
        "rationale: Approved the rendered invariant checklist.\n", ""
    )
    (root / DECISIONS).write_text(text, encoding="utf-8")
    with pytest.raises(InvariantsError, match="missing field"):
        check_g1(root / BOARD)


@pytest.mark.parametrize("consumer", ["G3", "G5"])
def test_g3_and_g5_refuse_changed_invariants(consumer: str, tmp_path: Path) -> None:
    root = _root(tmp_path)
    _render_and_approve(root)
    require_g1_approval(root / BOARD, consumer)
    path = root / INVARIANTS
    path.write_text(
        path.read_text(encoding="utf-8").replace(
            'statement: "AIN0 carries the ADC non-inverting input"',
            'statement: "AIN0 carries a different signal"',
        ),
        encoding="utf-8",
    )
    render_board(root / BOARD)
    with pytest.raises(InvariantsError, match=f"{consumer}:.*differs from the G1-approved"):
        require_g1_approval(root / BOARD, consumer)


@pytest.mark.parametrize("consumer", ["G3", "G5"])
def test_g3_and_g5_require_g1_approval(consumer: str, tmp_path: Path) -> None:
    root = _root(tmp_path)
    render_board(root / BOARD)
    with pytest.raises(InvariantsError, match=f"{consumer}: no G1 approval"):
        require_g1_approval(root / BOARD, consumer)
