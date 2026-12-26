# ADR 0011 — G3 accepts matched net-label pairs across schematic groups

- Status: Accepted (operator-approved SSOT amendment)
- Date: 2026-12-26
- Scope: Stage 3 G3 wiring and connectivity contract
- Related: `README.md` (Stage 3, §7 G3); `docs/specs/schematic_generation.md`;
  `docs/adr/0010_schematic_engine_choice.md`;
  `docs/plans/019_schematic_engine_migration.md` (TASK-2); `harness/gates/connectivity.py`

## Context

The plan 018 pilot recorded NO-GO for copperhead under the wire-only G3 rule: the
engine draws wires locally and uses matched global-label pairs for long-range or
cross-group signal nets. The operator directed (D-13) a G3 amendment accepting
matched net-label pairs for such signal nets while keeping wires preferred where
the engine routes them. `harness/gates/connectivity.py` and its G3 caller in
`harness/gates/schematic.py` previously treated labels as annotations only.

## Decision

G3 connectivity accepts a connected signal component pin joined to another
component pin by either a continuous wire or a matched net-label pair, subject to:

- a wire is required for every connection within one `schematic_layout.yaml` sheet
  group;
- matched label pairs are accepted only between different sheet groups;
- power/ground rails listed in the layout `rails` map keep wire and power-symbol
  connectivity semantics (a rail label is rejected as connectivity);
- an unmatched net label or a label-only same-group connection is a violation;
- NC pins remain explicit no-connect markers; NC labels are markers, not net labels;
- within-group annotation labels on a wire-connected net remain valid.

The gate loads the group partition from `design/schematic_layout.yaml` (`sheets`)
and rail names from `rails`; layout parsing is fail-closed. `README.md` and
`docs/specs/schematic_generation.md` own the normative wording; this ADR records
the decision and approval.

## Operator approval

```yaml
gate: G3
approval: true
date: 2026-12-26
actor: operator
rationale: >-
  Approved via the Question Tool: amend README Stage 3 and §7 G3 plus the
  schematic-generation specification to accept matched net-label pairs for
  long-range/cross-group signal nets, require wires within a group, keep
  wire/power-symbol semantics for rails, reject unmatched labels and label-only
  same-group connections, and keep NC pins explicit.
readme_sha256: bd1b7ac09152e0b0210f8d7bfc0afcd9cc170c9904eeb9134c0d650d092676bc
schematic_generation_sha256: 70940c02831b18915035f1b2b87a1b269d8b1b600ee864f3a93afecc91015f6a
```

## Consequences

- G3 accepts copperhead's long-range signal label pairs when endpoints belong to
  different layout groups; within-group connections still need continuous wires.
- The connectivity fixtures and G3 gate tests pin the accepted and rejected cases;
  no board schematic or approval is changed by this amendment.
- Any later relaxation of the rule is a new SSOT amendment requiring fresh
  operator approval.
