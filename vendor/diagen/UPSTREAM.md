# Upstream provenance

This directory is a vendored fork of the diagen layout engine.

- Upstream: https://github.com/Chaoos-404/diagen
- Pinned commit: `c59aa5079dc741c8fb00b7c2f3ca96ca1ffd20aa`
- Upstream version: `0.1.0`
- License: `GPL-3.0-or-later` (see `LICENSE`)
- Vendored: 2026-12-07
- Local patches: see `PATCHES.md`

## Sync policy

- The commit above is the only accepted upstream baseline. Do not track
  upstream branches or tags automatically.
- Updating the baseline is a deliberate change: bump the commit here, re-apply
  and re-record every local patch in `PATCHES.md`, then rerun
  `cd vendor/diagen && python3 -m unittest discover tests` and
  `.venv/bin/pytest tests/harness/test_diagen_vendor.py -q`.
- Diagen is a tool dependency, not an artifact owner. Board ids, net names and
  refdes never enter this tree.
- The `.git`, `.claude` and `.mcp.json` metadata from upstream is intentionally
  not vendored; only the importable package, examples, tests and license are.

## Distribution

The fork is `GPL-3.0-or-later`. Per ADR 0002 the operator decision is
internal-only use with no distribution; any future distribution needs a new
GPL-compatible decision recorded there first.
