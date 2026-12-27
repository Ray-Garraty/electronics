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

- matched label pairs are accepted within or across `schematic_layout.yaml` groups;
  wires remain preferred where the engine routes them;
- a lone net label is a valid annotation only on an already wire-connected net; a
  label that is a pin's only connection and has no matching pair is a violation;
- power/ground rails listed in the layout `rails` map keep wire and power-symbol
  connectivity semantics (a rail label is rejected as connectivity);
- NC pins remain explicit no-connect markers; NC labels are markers, not net labels.

The gate loads rail names from `rails`; layout parsing is fail-closed. `README.md`
and `docs/specs/schematic_generation.md` own the normative wording; this ADR records
the decision and approval. The 2026-12-27 amendment below supersedes the earlier
same-group wire requirement: copperhead 0.15.1 draws matched label pairs inside a
functional group whenever a net run exceeds its 50.8 mm wire span, while the §6.1
partition keeps a complete cascade in one group.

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

- G3 accepts copperhead's long-range signal label pairs within or across layout
  groups; wires remain preferred where the generator routes them.
- The connectivity fixtures and G3 gate tests pin the accepted and rejected cases;
  no board schematic or approval is changed by this amendment.
- Any later relaxation of the rule is a new SSOT amendment requiring fresh
  operator approval.

## Amendment 2026-12-27 — matched label pairs within a group

Operator review of the first copperhead migration run (`ph_orp_ise`,
`ecotitr_main`) showed the engine drawing matched net-label pairs inside a
functional group when a signal run exceeds its wire span, and placing a lone
annotation label on a fully wired net. Splitting the cascades to force cross-group
pairs would violate the §6.1 partition. The operator directed adapting the
specification to copperhead's real capabilities rather than patching the engine.

```yaml
gate: G3
approval: true
date: 2026-12-27
actor: operator
rationale: >-
  Approved via the Question Tool: adapt README Stage 3 and §7 G3 plus the
  schematic-generation specification to copperhead's real capabilities — accept
  matched net-label pairs within or across groups, allow a lone annotation label
  on a wire-connected net, keep rails wire/power-symbol only, and reject an
  unmatched label that is a pin's only connection.
readme_sha256: 938cb4a596db178aa65cad4a677e997031df8c39f8b6e04b27b04b227910d5bd
schematic_generation_sha256: a361103a7ee7291871217d72e0e53eb485adf45f97651ec16172cff8e971b48c
```
