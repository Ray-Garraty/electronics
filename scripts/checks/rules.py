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
    "STY-009": "scripts.checks.dead_code",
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
    "PROC-001": "scripts.checks.feeds",
    "PROC-002": "scripts.checks.timeouts",
    "PLN-001": "scripts.checks.plans",
    "PLN-002": "scripts.checks.plans",
    "PLN-003": "scripts.checks.plans",
    "PLN-004": "scripts.checks.plans",
    "PLN-005": "scripts.checks.plans",
    "PLN-006": "scripts.checks.plans",
    "PLN-008": "scripts.checks.plans",
    "PLN-009": "scripts.checks.plans",
    "PLN-010": "scripts.checks.plans",
    "PLN-011": "scripts.checks.plans",
    "ISS-001": "scripts.checks.issues",
    "ISS-002": "scripts.checks.issues",
    "ISS-003": "scripts.checks.issues",
    "ISS-004": "scripts.checks.issues",
    "ISS-005": "scripts.checks.issues",
    "ISS-006": "scripts.checks.issues",
    "ISS-007": "scripts.checks.issues",
    "ISS-008": "scripts.checks.issues",
}

CUSTOM_RULES: frozenset[str] = frozenset(
    rule for rule, implementation in IMPLEMENTED.items() if implementation.startswith("scripts.")
)
