from __future__ import annotations

from pathlib import Path

import pytest

from harness.common.gcode_contract import (
    MESSAGE_MARKERS_PATH,
    GcodeError,
    load_message_markers,
    parse_outline_cutter_diameter,
)

REPO_ROOT = Path(__file__).parents[2]
EXPECTED_KINDS = {"notice", "pause", "tool_change", "probe", "job_end"}


def test_marker_kinds_match_the_contract() -> None:
    contract = load_message_markers(REPO_ROOT)
    assert set(contract.markers) == EXPECTED_KINDS


def test_message_prefix_is_the_grammar() -> None:
    contract = load_message_markers(REPO_ROOT)
    assert contract.prefix == "MSG,"


def test_loader_reads_the_single_committed_file() -> None:
    contract = load_message_markers(REPO_ROOT)
    assert contract.path == REPO_ROOT / MESSAGE_MARKERS_PATH
    assert contract.source.startswith("https://")
    assert contract.version >= 1


def test_pausing_markers_require_m0() -> None:
    contract = load_message_markers(REPO_ROOT)
    for marker in contract.markers.values():
        if marker.pauses:
            assert "M0" in marker.requires
        else:
            assert marker.requires == ()


def test_every_marker_describes_its_effect() -> None:
    contract = load_message_markers(REPO_ROOT)
    for marker in contract.markers.values():
        assert marker.description


def test_missing_contract_fails_closed(tmp_path: Path) -> None:
    with pytest.raises(GcodeError, match="missing"):
        load_message_markers(tmp_path)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Change tool bit to cutter diameter 2.00000mm", 2.0),
        ("cutter diameter 0.8 mm", 0.8),
        ("Установите сверло Ø3 мм и подключите Z-щуп", None),
        ("Change tool bit to V-bit 0.1 мм, 25°", None),
    ],
)
def test_parse_outline_cutter_diameter(text: str, expected: float | None) -> None:
    assert parse_outline_cutter_diameter(text) == expected
