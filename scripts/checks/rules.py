from __future__ import annotations

# Every commit-gate rule in docs/code_style.md maps to its implementation.
# DRIFT-004 compares this registry with the catalog table.
IMPLEMENTED: dict[str, str] = {
    "STY-001": "ruff format --check",
    "STY-002": "ruff check",
    "STY-003": "pyright strict",
    "STY-004": "shfmt -d",
    "STY-005": "shellcheck",
    "STY-006": "scripts.checks.paths",
    "STY-007": "ruff T20",
    "STY-008": "ruff C901",
    "SEC-001": "ruff S",
    "SEC-002": "ruff S",
    "CMT-001": "scripts.checks.comments",
    "CMT-002": "scripts.checks.comments",
    "ARCH-001": "scripts.checks.arch_001",
    "ARCH-002": "scripts.checks.generated",
    "ARCH-004": "scripts.checks.import_layers",
    "ARCH-005": "scripts.checks.generated",
    "ARCH-006": "scripts.checks.shell_wrappers",
    "DSG-001": "scripts.checks.symbols",
    "CFG-001": "scripts.checks.configs",
    "CFG-002": "scripts.checks.configs",
    "CFG-003": "opencode debug config",
    "CFG-004": "uv lock --check",
    "CFG-005": "scripts.checks.generated",
    "PLN-001": "scripts.checks.plans",
    "PLN-002": "scripts.checks.plans",
    "PLN-003": "scripts.checks.plans",
    "PLN-004": "scripts.checks.plans",
    "PLN-005": "scripts.checks.plans",
    "PLN-006": "scripts.checks.plans",
    "PLN-008": "scripts.checks.plans",
}

CUSTOM_RULES: frozenset[str] = frozenset(
    {
        "STY-006",
        "CMT-001",
        "CMT-002",
        "ARCH-001",
        "ARCH-002",
        "ARCH-004",
        "ARCH-006",
        "DSG-001",
        "CFG-001",
        "CFG-002",
        "PLN-001",
        "PLN-002",
        "PLN-003",
        "PLN-004",
        "PLN-005",
        "PLN-006",
        "PLN-008",
    }
)
