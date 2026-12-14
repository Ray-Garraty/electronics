from __future__ import annotations

from pathlib import Path

import pytest

from harness.common.gcode_contract import (
    GRBL_RESPONSES_PATH,
    GcodeError,
    load_grbl_responses,
)

REPO_ROOT = Path(__file__).parents[2]
EXPECTED_ERRORS = {f"error:{number}" for number in (*range(1, 18), *range(20, 39))}
EXPECTED_ALARMS = {f"ALARM:{number}" for number in range(1, 11)}
EXPECTED_CODES = EXPECTED_ERRORS | EXPECTED_ALARMS


def test_every_classified_code_is_in_the_table() -> None:
    responses = load_grbl_responses(REPO_ROOT)
    assert set(responses.responses) == EXPECTED_CODES


def test_every_table_row_is_reachable() -> None:
    responses = load_grbl_responses(REPO_ROOT)
    for code in sorted(responses.responses):
        row = responses.responses[code]
        assert row.code == code
        assert row.cause
        assert row.checks


def test_loader_reads_the_committed_file() -> None:
    responses = load_grbl_responses(REPO_ROOT)
    assert responses.path == REPO_ROOT / GRBL_RESPONSES_PATH
    assert responses.source.startswith("https://")
    assert responses.version >= 1


def test_missing_contract_fails_closed(tmp_path: Path) -> None:
    with pytest.raises(GcodeError, match="missing"):
        load_grbl_responses(tmp_path)
