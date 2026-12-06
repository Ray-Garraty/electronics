from __future__ import annotations

from pathlib import Path

import pytest

from harness.gates.gcode import GcodeError, load_dialect

REPO_ROOT = Path(__file__).parents[2]

EXPECTED_G = {
    "G0",
    "G1",
    "G2",
    "G3",
    "G4",
    "G10",
    "G17",
    "G18",
    "G19",
    "G20",
    "G21",
    "G28",
    "G28.1",
    "G30",
    "G30.1",
    "G38.2",
    "G38.3",
    "G38.4",
    "G38.5",
    "G40",
    "G43.1",
    "G49",
    "G53",
    "G54",
    "G55",
    "G56",
    "G57",
    "G58",
    "G59",
    "G61",
    "G80",
    "G90",
    "G91",
    "G91.1",
    "G92",
    "G92.1",
    "G93",
    "G94",
}
EXPECTED_M = {"M0", "M1", "M2", "M3", "M4", "M5", "M7", "M8", "M9", "M30"}
EXPECTED_WORDS = {"F", "I", "J", "K", "L", "N", "P", "R", "S", "T", "X", "Y", "Z"}


@pytest.fixture(scope="module")
def dialect():
    return load_dialect(REPO_ROOT, "grbl_1_1")


def test_supported_g_codes_match_grbl_v1_1(dialect) -> None:
    assert set(dialect.g_codes) == EXPECTED_G


def test_supported_m_codes_match_grbl_v1_1(dialect) -> None:
    assert set(dialect.m_codes) == EXPECTED_M


def test_supported_words_match_grbl_v1_1(dialect) -> None:
    assert dialect.words == EXPECTED_WORDS


def test_unsupported_commands_are_absent(dialect) -> None:
    for code in ("G64", "G81", "G90.1", "G43"):
        assert code not in dialect.g_codes
    assert "M6" not in dialect.m_codes


def test_generator_flags_disable_unsupported_defaults(dialect) -> None:
    assert set(dialect.generator_flags) == {
        "--nog81",
        "--nog91-1",
        "--nog64",
        "--nom6",
    }


def test_emitted_codes_are_permitted(dialect) -> None:
    permitted = {
        code for code, spec in {**dialect.g_codes, **dialect.m_codes}.items() if spec.permitted
    }
    assert {"G0", "G1", "G4", "G21", "G90", "G94"} <= permitted
    assert {"M0", "M2", "M3", "M5", "M9"} <= permitted
    assert {"G20", "G28", "G93", "G91.1", "M30"}.isdisjoint(permitted)


def test_modal_groups_cover_supported_codes(dialect) -> None:
    supported = set(dialect.g_codes) | set(dialect.m_codes)
    assert set(dialect.modal_group_of) <= supported
    assert dialect.modal_group_of["G1"] == "motion"
    assert dialect.modal_group_of["M3"] == "spindle"


def test_missing_dialect_fails_closed() -> None:
    with pytest.raises(GcodeError, match="missing"):
        load_dialect(REPO_ROOT, "does_not_exist")
