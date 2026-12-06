# ADR 0001 — Datasheet provenance and parameter control for AI-agent-selected components

- Status: Accepted; Increment 0 implemented and wired into G2; full architecture deferred
- Date: 2026-12-05
- Updated: 2026-12-06
- Scope: agent-driven component selection (README.md §3 Stage 2, §6.8, §7)
- Related: `AGENTS.md`, `docs/plans/harness-rollout.md` (Phase 4), `docs/code_style.md`

## Context

The workflow lets an AI agent choose components and assert their technical
characteristics. The failure mode under discussion is hallucination: the agent
states a value that looks plausible but was never read from a source. A related,
more dangerous failure is misreading: a real datasheet is present, but the agent
takes the wrong row, the wrong column, the wrong variant, or the wrong condition,
and the resulting number is indistinguishable from a correct one.

Downloading a datasheet does not, by itself, remove this class of error. It moves
the failure from "invented a number" to "read the wrong line". The second is
harder to notice because it is backed by a real document and is therefore more
plausible to both the agent and the human reviewer.

## Decision

1. Treat the problem as two separate properties and do not conflate them:

   - **Property A — provenance.** The number came from a document, not from the
     model's memory. This is structural and cheap to enforce.
   - **Property B — correctness.** The number taken is the right number, for the
     right variant, under the right conditions. This is semantic and expensive.

2. Spend the first increment on Property A only.

3. The first increment is the smallest check that closes the largest hole:
   **for every selected BOM part, a datasheet artifact must exist and the
   extracted-parameter record must be non-empty. A missing datasheet or missing
   extracted parameters is a FAIL.**

4. Proceed incrementally: close the biggest hole now, patch smaller holes as
   they appear in real work. Do not pre-build a system that covers every edge
   case before there is a consumer.

The full target architecture is recorded below to fix direction and to prevent
each later increment from contradicting the others. The full architecture is not
part of the first increment.

## Definitions

- **Provenance (A):** a verifiable pointer from a stored value to a location in a
  specific document (file, hash, page, table, row, column, span).
- **Correctness (B):** the extracted value is the intended parameter for the
  intended orderable variant under conditions that cover the project's operating
  envelope.
- **Orderable code:** the full orderable part number (package and grade), not the
  base family MPN.
- **Locator:** the machine-readable address of a cell (document + page + table +
  row label + variant column + span).

## Agreed first increment

Coverage was initially defined as closure over `param_ref` (every parameter
referenced by the BOM, invariants or rationale must resolve to an extracted
parameter backed by that part's datasheet). To avoid building edge-case
machinery up front, the first implementation is narrowed to the minimal presence
rule:

- For each row of `bom/selected.csv`, resolve the catalog variant.
- The variant must have a committed datasheet artifact.
- The variant must have an extracted-parameter record with at least one entry.
- Anything missing is a FAIL, not a warning.

Deferred to later increments: allowlist/domain checks, ordering-table identity
checks, span/hash chains, orphan detection, coverage reports, gate ledger entries.

Resolved minimal contract (2026-12-06):

- `bom/selected.csv` requires the columns `ref` and `variant`; extra columns are
  allowed and ignored by this check.
- The catalog variant resolves to
  `lib/components/<variant>/<variant>.yaml`, which must be committed.
- The datasheet artifact is any committed, non-empty file under
  `lib/components/<variant>/datasheets/` or a committed
  `lib/components/<variant>/datasheet.*`.
- The extracted-parameter record is
  `lib/components/<variant>/params.yaml`, committed, with at least one non-empty
  parameter entry (mapping or list of mappings).
- Artifact form: committed page crop plus extracted text plus the doc record;
  the full PDF remains in an ignored cache. Provenance after cache loss is of the
  committed crop/text, not of the original PDF.
- Threat model: benign hallucination only. Adversarial forgery remains the
  conditional Increment 4 concern.

This is presence only: it does not prove document identity, variant identity, or
parameter correctness.

Sequencing reality: the repository has the Phase 1 walking skeleton, the Phase 2
machine profile and the Phase 4 catalog/BOM flow. The Increment 0 gate is
implemented as `harness/gates/datasheet.py`, can be run with
`pcb datasheet check`, and runs inside `pcb bom check` (G2) for every selected
part.

## Proposed full architecture (target design, not yet implemented)

The target is a provenance pipeline in which the agent can only point at
locations, a deterministic extractor is the only writer of values, and every
value is traceable to a document and to the conditions under which it is
specified.

### 1. Artifact / SSOT layer

```
lib/components/<variant>/
  <variant>.yaml          # identity: orderable code, package, symbol, footprint, pin_map
  datasheet.<ext>         # committed source artifact (see caveats on bytes vs crops)
  datasheets/<doc_id>.yaml# doc record: url, domain, sha256, bytes, pages, fetched_at, run_id, revision (raw)
  params.yaml             # SSOT of extracted parameters with provenance
  models/                 # optional simulation models
```

`params.yaml` is the single source of truth for extracted parameters. It is
committed, reviewed once, then frozen. Boards and BOMs consume it; they never
copy values.

Each parameter record carries provenance, not just a number:

```yaml
- id: ib_max
  raw: "±70"                 # literally doc.text[span]
  span: [128417, 128421]     # normalized-text offsets (inclusive/exclusive made explicit)
  unit_span: [128390, 128400]# span of the table's unit header; unit is derived, never agent-supplied
  doc_sha256: "3f2a…"
  run_id: ds_0042
```

`value` and `unit` are derived from `raw` (and the unit header span) by a pinned
parser. They are not authored fields. `kind` (min/typ/max/abs_max) is derived
from the row/column locator where possible; if it cannot be derived, it is not
asserted in Property A.

### 2. Acquisition layer

```
pcb datasheet fetch <variant>   -> doc record + bytes (ignored cache) + page crop/text (committed)
pcb datasheet extract <doc> <locator> -> param record
```

- Fetch is restricted to an allowlist of domains (manufacturer and authorized
  distributors), so a fabricated or arbitrary PDF cannot be introduced as a
  source.
- `sha256` is computed by the tool, never by the agent.
- Identity checks at ingest (cheap, deterministic):
  - the target orderable code appears in the ordering table;
  - an electrical-characteristics/specifications section exists;
  - a text layer exists, otherwise an OCR path is taken and marked as a weaker
    provenance tier;
  - revision and date are recorded as raw text, not parsed and gated.
- Ingest rejects an application note in place of a datasheet, a family overview
  without the required grade, and wrong mirrors.

### 3. Extraction layer (deterministic)

- The extractor is the only writer of `params.yaml`; the agent supplies a locator
  and never a value, unit, or kind.
- PDF text normalization is pinned by library and version; the produced text and
  its hash are stored so that spans are stable across re-extraction.
- The `raw -> value/unit` parser is pinned and tested against a small corpus of
  adversarial cells (sign, ranges, header unit vs cell unit, footnote markers).
- The unit is read from the table header span, not inferred. This closes the
  "pA instead of nA" and "typ instead of max" hole, which is an attribute error
  rather than a magnitude error.

### 4. Provenance / integrity gate (G-Param, within G2 and G4)

All checks are deterministic and fail closed. No provenance is a FAIL, not a
warning.

- **External key / no orphans:** each parameter references a `run_id`; the run
  exists; its `doc_sha256` matches a fetch record; the parameter cannot exist
  without a document.
- **Integrity:** `raw == doc.text[span]`, and `value == parse(raw)` for that span.
  The gate recomputes; it never trusts a stored value.
- **Pointer re-resolution:** the saved span is re-located from the row label and
  the exact variant column, not replayed from a saved bbox. Replaying a bbox
  proves only that the same cell is read twice; re-resolution is what catches the
  wrong-row error that motivates Property B.
- **Unit dimension:** a declared dimension per `param_id`; `pA` cannot become a
  voltage parameter.
- **Locator uniqueness:** the locator predicate is `(normalized row label, exact
  variant column)`. Zero matches is fabrication; more than one is ambiguity and
  goes to the operator. A minimal locator grammar is therefore unavoidable even
  for Property A.
- **Conditions coverage (B):** the parameter's test-condition space covers the
  project's operating envelope. Distinguish `tested_at` (a point) from
  `specified_over` (a range), `typ` at 25 °C from `max` over temperature, and
  `absolute maximum` from `recommended operating`.
- **Cross-field consistency:** `min <= typ <= max`; `abs_max > recommended max`;
  supply range contains the project rail; `LSB = FSR / 2^N`; pin count equals
  symbol pins equals footprint pads.
- **Ordering/envelope sanity:** per-device-class expected ranges (for example
  CMOS op-amp Ib in fA..pA) sourced as their own SSOT; mismatches are WARN to a
  human, not FAIL, because legitimate exceptions exist.
- **Cross-check (B):** compare against independent evidence such as ngspice model
  metrics, the official KiCad library for pinout, and distributor parametric
  tables. Distributor data is secondary only. Disagreement quarantines and asks a
  human; it never auto-picks.

### 5. Agent-output discipline

The real leak is not only the catalog but free-text agent artifacts
(`bom/candidates.csv`, `bom/sourcing_notes.md`, rationales). The control is to
make those artifacts structurally numeric-free:

- Parameter columns and values in BOM and sourcing notes are rendered from
  `params.yaml`; the agent writes only `param_ref` (for example `U3.ib_max`), and
  the renderer prints the value with its citation.
- A lint rejects bare electrical quantities in agent-authored parameter claims.
  The lint is a backstop, not a proof: it misses `0.07 nA`, `7e-11 A`, ranges and
  unitless cells, and it must not flag operator requirements in the TS or
  computed design values.

### 6. Human gate and error budget

- The thing the human reviews is a small **error-budget artifact**, not the whole
  BOM: roughly ten decision-critical parameters, each shown as
  `parameter -> datasheet citation -> contribution to budget -> margin`.
- The set of gated parameters is derived from the budget by dominance, not from
  catalog completeness. This resolves the chicken-and-egg between "which
  parameters matter" and "what to extract".
- Decisions use worst-case over the operating range with an explicit margin, not
  typ, so a swapped typ/max usually surfaces in the budget.
- Approval is recorded in `spec/decisions.md` with the parameter-version hash.

### 7. Identity and sourcing authenticity

- Resolve to the full orderable code with evidence of existence before any
  parameter work. Different package or grade implies a different footprint.
- Record the source class (authorized distributor vs marketplace). For critical
  parts, choosing a marketplace is an operator decision, not an agent default.

### 8. Audit and change control

- The parameter-version hash is recorded in the gate ledger. Correcting a
  datasheet reading invalidates dependent gates (G2/G4/G5) rather than silently
  changing the basis of an approval.
- Parameter criticality tiers and gate dependency edges bound the blast radius,
  so a typo in a non-critical parameter does not invalidate layout.
- Committed page crops plus the full-document hash support post-facto audit; the
  full PDF lives in an ignored cache.

### Data flow

```
allowlisted URL
   -> fetch: bytes + sha256 + doc record (+ committed page crop/text)
   -> extract(locator): raw + span + unit_span + doc_sha + run_id
   -> G-Param: chain check, integrity, pointer re-resolution, units, uniqueness, conditions
   -> render: BOM/sourcing parameter columns from params.yaml
   -> human: error-budget review (parameter -> citation -> margin)
   -> ledger: parameter-version hash and approvals
```

## Caveats and limitations

- **Provenance is not correctness.** A proves the number came from the document.
  It does not prove it is the intended number; that is B and is deferred.
- **Re-extraction alone is not verification.** A deterministic extractor
  reproduces the same misread. Correctness requires pointer re-resolution and
  independent checks, not a second run of the same reader.
- **`raw == text[span]` is a tautology only under a pinned normalization.** Any
  library or version change can shift offsets. Spans must be paired with a text
  hash; literal offsets are fragile (a three-character `±70` in a four-character
  span, for example).
- **Hash without retained bytes is inert.** A `sha256` proves identity only while
  the bytes remain available. If the PDF lives only in an ignored cache and the
  URL rots, provenance cannot be re-verified. A durable artifact store or an
  explicit acceptance of provenance decay is required.
- **Identity is its own axis.** A base MPN can be real while the orderable
  variant does not exist, or the datasheet column can cover a different grade or
  package. Existence of the exact orderable code must be proven before parameter
  work.
- **Family datasheets.** Multi-part documents invite reading a neighboring
  column. The column header must resolve to the exact orderable code; a base
  family header is not sufficient.
- **Downloaded PDF alone does not help.** RAG without page/coordinate anchors
  improves recall but not verification. "Are you sure?" and self-consistency in
  the same context add almost nothing. A larger model shifts error frequency, not
  the class.
- **OCR tier.** For scanned documents, provenance is of the OCR text, not of the
  printed page. This must be labeled as a weaker tier.
- **Envelope heuristics are claims too.** Per-class expected ranges must be a
  sourced SSOT; otherwise they become a new unverified oracle. Treat as WARN.
- **Macro-models are incomplete.** Many SPICE models do not model Vos or Ib, so a
  mismatch may be the model, not the reading. Declare coverage explicitly.
- **Distributor parametric data is secondary.** It frequently inherits or
  introduces errors; using it as primary copies those errors into the SSOT.
- **Lint is evadable.** A regex over quantities misses many representations and
  collides with operator/computed numbers. Prefer structurally numeric-free
  artifacts; treat lint as a backstop scoped to agent claims.
- **"The agent cannot write" is a permission claim.** In this repository the
  agent has write/edit tools. The guarantee holds only if file writes are denied
  and fetch/extract logs are tamper-resistant or outside agent-writable space.
  Two threat models must be named explicitly:
  - *benign hallucination* — the agent writes from memory but does not forge
    logs; the structural design is sufficient;
  - *adversarial forgery* — the agent can fabricate a run record and a matching
    cache entry; then the log, cache and committed text must be signed or
    write-protected, or the "structural" claim is false.
- **Complexity and cost.** The full architecture adds: a catalog parameter
  schema, a canonical parameter registry, a pinned extractor, a provenance and
  page-text store, a durable document store, a conditions model bound to
  `spec/parsed.json`, the error-budget artifact, G-Param, an identity gate, and
  ledger dependency edges. This is a phase, not a commit; hence the incremental
  policy.
- **Copyright / redistribution.** Committing extracted page crops or derived page
  text may be sensitive under the datasheet's terms; internal-use policy should
  be explicit.

## Rejected alternatives

- Download (or attach) the datasheet and assume the problem is solved.
- RAG over datasheets without page/coordinate anchors.
- "Are you sure?" and self-consistency checks in the same context.
- A larger model as the fix.
- Trusting distributor parametric tables as the primary source.
- Letting the agent author values, units, or kinds.
- Storing `value` without recomputing it at the gate.
- Building the full edge-case system before the first real consumer exists.

## Incremental plan

- **Increment 0 (implemented):** minimal presence check — selected part has a
  datasheet and a non-empty extracted-parameter record.
- **Increment 1:** span/hash provenance, closure over every `param_ref`, unit
  dimension, locator uniqueness, value recomputation at the gate.
- **Increment 2:** pointer re-resolution, canonical parameter registry/controlled
  vocabulary, identity hardening (exact orderable code in ordering table),
  conditions-vs-TS semantics.
- **Increment 3:** independent cross-checks, error-budget artifact driven by
  dominance, parameter criticality tiers and dependency edges.
- **Increment 4 (conditional):** adversarial hardening (tamper-resistant
  ledger/cache) if the threat model requires it.

## Consequences

- Positive: the largest failure class (numbers with no source) is closed cheaply
  and early; later increments have a fixed direction; the human review surface
  shrinks from a whole BOM to a small, cited error budget.
- Negative: the first increment is intentionally weak and does not prove
  correctness; a false sense of security is a risk if the scope is not stated.
  The full architecture is multi-artifact and must be phased.
- Risk: if the artifact layout and the threat model are not fixed early, later
  increments may need rework. The durable document store and the exact form of
  the committed datasheet artifact are the two decisions with the widest blast
  radius.

## Open questions

- What columns does `bom/selected.csv` carry beyond the minimal `ref, variant`
  contract, and how does a BOM row bind to `param_ref`?
- Does G-Param run inside G2 only, or also at G4 when simulation consumes
  parameters?
- How are parameter criticality tiers defined, and which gates depend on which
  parameters?

## References

- `README.md` §3 Stage 2 (component selection), §4 (workspace tree), §6.8
  (catalog variants and pin maps), §7 (verification gates).
- `AGENTS.md` — evidence over invention; spec first, tests second, code last;
  no silent assumptions; human approvals stay human.
- `docs/plans/harness-rollout.md` — Phase 4 (catalog, BOM, Stage 2 / G2);
  gates before governed code.
- `docs/code_style.md` — commit gate policy and rule catalog.
