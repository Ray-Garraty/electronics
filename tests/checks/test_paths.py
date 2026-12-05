from __future__ import annotations

from scripts.checks.paths import check_path


def test_rejects_uppercase_component() -> None:
    assert check_path("harness/BadName.py") is not None


def test_rejects_space_in_component() -> None:
    assert check_path("lib/machine/bad name.yaml") is not None


def test_accepts_snake_case() -> None:
    assert check_path("harness/good_name.py") is None


def test_ignores_markdown_and_out_of_scope() -> None:
    assert check_path("scripts/provision/dev_pc/README.md") is None
    assert check_path("README.md") is None
