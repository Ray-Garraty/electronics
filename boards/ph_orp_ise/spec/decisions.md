# Decision log

Each approval records the date, actor, rationale and the hash of the approved
artifact. Human gates remain human decisions.

## Requirement decisions (Stage 0, pre-G0)

Requirement decisions from the TZ discussion. They are not gate approvals; G0 is
deterministic and G1/G2/G3/G5 remain human gates. The TS itself is a draft for
operator approval.

```yaml
decisions:
  - id: REQ-001
    date: 2026-12-06
    actor: operator+agent
    topic: board_id
    decision: "ph_orp_ise"
    rationale: "Плата поддерживает pH, ОВП и ISE; id не должен ограничиваться pH/ORP."
  - id: REQ-002
    date: 2026-12-06
    actor: operator+agent
    topic: input_range
    decision: "±1000 mV this iteration; ±2000 mV future upgrade"
    rationale: "TLC4502 CMVR 0…2,7 В при 5 В и ADS1115 при 3,3 В не позволяют ±2 В; ОВП-электрод используется в подмножестве до ±1000 мВ."
  - id: REQ-003
    date: 2026-12-06
    actor: operator+agent
    topic: supply
    decision: "5 V analog (TLC4502, REF3025) + 3.3 V digital (ADS1115, I2C) from host; no on-board boost"
    rationale: "5 В нужно TLC4502; 3,3 В даёт совместимость I2C с ESP32 и укладывает входы ADS1115 в 0…3,3 В."
  - id: REQ-004
    date: 2026-12-06
    actor: operator+agent
    topic: process
    decision: "single-sided milled FR-4 + driven guard ring; back copper left in stock and manually tied to AGND as a shield (not a verified plane)"
    rationale: "Экран от помех; ручное соединение — операция runbook, не верифицированный полигон. Удаление/двухслойный процесс не требуются."
  - id: REQ-005
    date: 2026-12-06
    actor: operator+agent
    topic: noise
    decision: "acceptance: with BNC shorted (center to shield = VG) the reading span is <= +/-0.1 mV (200 uVpp); 4-sample averaging allowed"
    rationale: "Пользователь требует только этот тест. При коротком входе Ib TLC4502 не вносит вклада; шум определяется ADS1115. По TI SBAS444E Table 6-1 (VDD=3.3 V, FSR=+/-1.024 V, 8 SPS): 31.25 uV RMS (31.25 uVpp in the table); 187.5 uV belongs to FSR=+/-6.144 V. 4-sample averaging gives ~15.6 uV RMS."
  - id: REQ-006
    date: 2026-12-06
    actor: operator+agent
    topic: reference_topology
    decision: "BNC shell and 4 mm banana tied to one VG = 1.25 V (REF3025 2.5 V divided by 2 and buffered); no switch"
    rationale: "TLC4502 CMVR 0…2,7 В: VG=1,25 В центрирует ±1 В (0,25…2,25 В)."
  - id: REQ-007
    date: 2026-12-06
    actor: operator+agent
    topic: input_protection
    decision: "high-Z side: series R4 = 1 MOhm only; no GDT/TVS; +/-15 V withstand not guaranteed. ADC-side protection is REQ-013."
    rationale: "Минимум утечек и ёмкости на high-Z узле; защита high-Z ограничена ESD-структурами ОУ."
  - id: REQ-008
    date: 2026-12-06
    actor: operator+agent
    topic: form_factor
    decision: "~60x45 mm; BNC and banana on board; 5-pin 2.54 mm header (5V,3V3,GND,SDA,SCL)"
    rationale: "Стендовый вариант; точный порядок контактов — Stage 3."
  - id: REQ-009
    date: 2026-12-06
    actor: operator+agent
    topic: isolation
    decision: "no galvanic isolation in the first iteration"
    rationale: "Проще и тише; ограничение при заземлённых сосудах/растворах."
  - id: REQ-010
    date: 2026-12-06
    actor: operator+agent
    topic: components
    decision: "stock parts: TLC4502CDR + REF3025 + ADS1115; TLC2652 rejected"
    rationale: "TLC4502: Ib 1 pA typ / 60 pA max @25 C / 500 pA max full range. TLC2652: 4 pA typ / 60 pA max @25 C / 100 pA max full range. TLC4502 kept for lower typ Ib and the already accepted circuit; TLC2652 is not worse over temperature. OPA928 excluded by availability/price. Exact orderable codes (candidates REF3025AIDBZR, ADS1115IDGSR) are fixed at Stage 2."
  - id: REQ-011
    date: 2026-12-06
    actor: operator+agent
    topic: adc_config
    decision: "ADS1115: PGA=4 (+/-1.024 V), 8-16 SPS, ADDR=GND (0x48), VDD=3.3 V"
    rationale: "PGA=4 даёт LSB 31,25 мкВ; 3,3 В совместимо с ESP32 и укладывает 0,25…2,25 В в 0…3,3 В."
  - id: REQ-012
    date: 2026-12-06
    actor: operator+agent
    topic: future_upgrade
    decision: "future: femtoampere input op-amp (LMP7721/ADA4530-1) for guaranteed 0.1 mV at 150 MOhm and +/-2 V"
    rationale: "Только femtoampere Ib снимает ограничение TLC4502; TLC4502 может остаться буфером VG."
  - id: REQ-013
    date: 2026-12-06
    actor: operator
    topic: ts_approval
    decision: "ts.md approved as the Stage 0 baseline for Stage 1 invariants"
    rationale: "Operator approved the draft TS in session; no requirement changes requested."
  - id: REQ-014
    date: 2026-12-06
    actor: operator
    topic: vg_divider_tolerance
    decision: "R1/R2 are 10 kOhm +/-1 % 0603 from the on-hand kit, selected as a measured pair so the divider ratio error is <=0.1 %; no 0.1 % parts purchased"
    rationale: "On-hand resistor stock is a 0603 +/-1 % assortment only. Pair-matching keeps VG within the TS 1.240-1.260 V window (REF3025 0.2 % + divider 0.1 % + Vos 0.1 mV); the differential reading (AIN0-AIN1) is independent of VG anyway. Procedure: measure R1/R2, pick a pair with R2/(R1+R2) within 0.1 % of 0.5, record measured values in the assembly notes. The 0.1 % thin film part remains a purchase alternative. Operator confirmed the kit holds >=5 pieces of 10 kOhm."
  - id: REQ-015
    date: 2026-12-06
    actor: operator
    topic: adc_clamp
    decision: "keep the on-hand BAT54 single Schottky clamp (D1-D4) instead of buying BAV199"
    rationale: "BAT54 is on hand and sits after R5/R6 = 1 kOhm on the low-impedance side, so its higher reverse leakage (~10-100 nA at the 1-3 V operating point) gives an error well below the 1 mV target. TS 2.12 already defers the exact clamp device to Stage 2."
    superseded_by: REQ-017
  - id: REQ-016
    date: 2026-12-06
    actor: operator
    topic: reference_accuracy
    decision: "keep the on-hand REF3025A (0.2 %) rather than buying the 0.1 % REF3025E"
    rationale: "With the measured divider pair, VG = 1.244-1.256 V, inside the TS 1.240-1.260 V window. A tighter reference adds no required margin and needs a purchase; REF3025E remains a candidate alternative."
  - id: REQ-017
    date: 2026-12-08
    actor: operator
    topic: adc_clamp_topology
    decision: "remove D1/D3/D4; keep only D2 as the AIN0 upper clamp, oriented anode-on-AIN0 / cathode-on-+3V3"
    rationale: "D1/D3 (GND clamps) cannot conduct: U1 is single-supply and its output never goes below AGND, so they protect nothing. D4 (AIN1 upper clamp) only matters under a U1B fault; VG is a defined 1.25 V buffer in normal operation. D2 protects the routine long-duration case: with the electrode disconnected, U1A output sits near 5 V for hours and would drive AIN0 above the ADS1115 VDD+0.3 limit; R5 alone limits the current into the internal ESD diode but does not bound the voltage, so D2 holds AIN0 near 3.6 V and moves the current into a robust Schottky. This relaxes TS 2.10 for AIN1: under a single U1B fault AIN1 may exceed VDD+0.3 but stays current-limited by R6 within the ADS1115 +/-10 mA abs-max input current. Correcting the orientation also changes the bat54_umw pin_map to {1:3, 2:1} (symbol K -> pad 3 cathode, symbol A -> pad 1 anode) so the copper keeps the anode on AIN0 while the schematic pinfunctions now match the physical part."
    supersedes: [REQ-015]
  - id: REQ-020
    date: 2026-12-31
    actor: operator+agent
    topic: aindiff_filter
    decision: "Add C7 = 100 nF (cc0805krx7r9bb104, X7R 0805, on hand stock 1) between AIN0 and AIN1."
    rationale: "Operator approved a differential capacitor across the ADS1115 input pair. With R5/R6 = 1 kOhm it forms a differential low-pass filter (fc about 796 Hz, tau about 0.2 ms) that limits wideband input noise and provides a local charge reservoir during ADC sampling. C7 is X7R rather than the Y5V decoupling assortment so its value stays stable over temperature and bias. DC operating point and differential gain are unchanged; the 0.1-10 Hz noise check remains within the G4 budget."
  - id: REQ-021
    date: 2026-12-31
    actor: operator+agent
    topic: opamp_selection
    decision: "Replace U1 TLC4502CDR with LMC6062AIMX/NOPB (LMC6062AI, SOIC-8); update TS §2.5 input-resistance requirement from 10^14 Ohm to 10^13 Ohm (10 Teraohm); record LMC6062AIMX as on-hand."
    rationale: "Operator approved the replacement and the TS 2.5 relaxation via the runtime Question Tool. LMC6062 datasheet SNOS631D gives RIN >10 Teraohm, Ib 10 fA typ / 4 pA max (LMC6062AI, -40..+85 C), Vos 100 uV typ / 350 uV max at 25 C / 900 uV max over temperature, GBW 100 kHz, Avol 140 dB, supply 4.5-15 V, SOIC-8 with the same standard dual-opamp pinout. Input resistance dominates for source impedance up to 1 GOhm, and the typ 10 fA bias current improves high-Z accuracy over TLC4502. Worst-case 25 C Vos of two channels is 0.7 mV, inside the +/-1 mV SIM-002 band; the 1.8 mV over-temperature worst case is covered by two-point calibration and bench characterization. BOM records the part as on hand per operator answer."
```

## Datasheet verification (pre-G2)

Date: 2026-12-06. Actor: agent. Operator decision: download for verification,
do not commit the PDFs.

Sources (official TI, cached outside the repo at `/tmp/opencode/datasheets/`,
not committed):
- TLC4501/TLC4502, TI SLOS221B (Rev. B), 40 pages,
  sha256 `4b4b5b81cf89ac762281dbd54e11ebac2303f23e5352107ef193922504728fec`.
- REF30/REF30E, TI SBVS032 (Rev. K), 37 pages,
  sha256 `71c2732f824439ab82a323975a167d637ff1f03c3eaf0b9b974c0d5829ac4d0a`.
- ADS111x, TI SBAS444E (Rev. E), 57 pages,
  sha256 `eefff4d412ce2dcd7e659f47238edc9b2fa02e5971f2625af730502033701834`.
- TLC2652, TI SLOS019E (Rev. E), 45 pages,
  sha256 `5ae9c4459b4f1528b12ca5cab034f50ff3eb27e6bb0e8328dd3ee5d058368b2a`.

Verified values:
- TLC4502: IIB 1 pA typ / 60 pA max @25 °C, 500 pA max full range (0–70 °C);
  VIC = VDD− … VDD+−2.3 V (0…2.7 V at 5 V); IDD 2.5 mA typ / 3.5 mA max
  @25 °C.
- TLC2652: IIB 4 pA typ / 60 pA max @25 °C, 100 pA max full range.
- REF3025 (DBZ): VOUT 2.495/2.5/2.505 V, initial 0.2 %; IQ 42 µA typ /
  50 µA max @25 °C, 59 µA over temperature; pin 1 IN, pin 2 OUT, pin 3 GND.
- ADS1115 (DGS): AIN0 = pin 4, AIN1 = pin 5; PGA=4 → FSR ±1.024 V,
  LSB 31.25 µV; noise 31.25 µV RMS / 31.25 µVpp at 8 SPS; IVDD 150 µA typ /
  200 µA max; analog input abs max GND−0.3 … VDD+0.3 V.

Corrections applied: TS §2.7 noise figure; TS §2.12 and REQ-010 TLC2652
rationale. Open for Stage 2: exact orderable codes and the committed datasheet
artifact. This note records verification only; it is not G-Param provenance.

## Datasheet verification 2026-12-31: LMC6062

Downloaded from the operator-provided ChipDip mirror, verified in /tmp, not
committed:
- LMC6062, TI SNOS631D (Rev. D, November 1994 revised March 2013), 10 pages,
  sha256 `f1dd605c178f733cb3d38ceaa556c164c8cf52288cb645dd1d70bc8861b9775f`.
- Verified values (LMC6062AI): Ib 10 fA typ / 4 pA max (boldface over
  -40..+85 C), IOS 5 fA typ / 2 pA max, RIN >10 Teraohm, Vos 100 uV typ /
  350 uV max at 25 C / 900 uV max over temperature, GBW 100 kHz, slew rate
  0.04 V/us, Avol 140 dB, supply 4.5-15 V, Iq 16 uA/amp, rail-to-rail output,
  SOIC-8 (D) pinout 1 OUTA / 2 INA- / 3 INA+ / 4 V- / 5 INB+ / 6 INB- /
  7 OUTB / 8 V+.
- Open: no 0.1-10 Hz noise curve is provided in SNOS631D; en is 83 nV/sqrt(Hz)
  at 1 kHz, and the bench noise check remains the acceptance test.

## G1 approval

Record the human approval as a fenced `yaml` block with `gate: G1`,
`approved: true`, `date`, `actor`, `rationale`, `invariants_sha256` and
`invariants_md_sha256`. `pcb invariants render` prints both hashes after writing
`spec/invariants.md`; approve only after reviewing that rendering.

```yaml
gate: G1
approved: true
date: 2026-12-10
actor: operator
rationale: "Operator re-approved the invariant checklist after the NT1 removal (single GND, one star tie per INV-021) and added INV-022: no component courtyard may overlap a mounting hole, a hard layout invariant checked at G5."
invariants_sha256: f37af8360459e4dbd6745b5bb111a19fa7cab1ec270c8e006d1048c75d401282
invariants_md_sha256: efd9ca99801341329e2dd93736d1321187da45e89d26a569c8f05789ecdb6c74
```

## G2 approval

Record the human approval as a fenced `yaml` block with `gate: G2`,
`approved: true`, `date`, `actor`, `rationale`, `selected_sha256` and
`candidates_sha256`. Any change to either CSV invalidates the approval.

```yaml
gate: G2
approved: true
date: 2026-12-06
actor: operator
rationale: "Operator approved the Stage 2 BOM: on-hand stock parts, ADS1115 from ChipDip, BAT54 clamp, RC0603 1% resistors with an R1/R2 measured pair, REF3025A kept."
selected_sha256: 57fff4036b3df3f7a2def597306e8d7e9cff476177e0b403341a56c95bd3bc31
candidates_sha256: c34b5bf3284523f19307c2f7add4c3524c6aa2572a0c8d4946bb9123fb0a59f7
```

## Superseding change 2026-12-08: ADC clamp topology (REQ-017)

REQ-017 removes D1/D3/D4 and keeps only D2 (AIN0 upper clamp, anode on AIN0).
This changes `spec/ts.md` (2.10, 2.12), `bom/selected.csv`, `bom/candidates.csv`
and the schematic. Consequences for the human gates:

- The G2 BOM approval above is **stale** (the selected/candidates CSVs changed)
  and must be re-approved by the operator with the new hashes.
- G3 is still unapproved; it must be approved by the operator after the
  regenerated schematic passes ERC and the layout checks.
- The agent does not self-approve any gate.


## G2 re-approval after REQ-017

The operator re-approved the BOM after the clamp reduction (REQ-017) changed
`bom/selected.csv` and `bom/candidates.csv`.

```yaml
gate: G2
approved: true
date: 2026-12-08
actor: operator
rationale: "Operator re-approved the Stage 2 BOM after REQ-017: single on-hand BAT54 (D2, AIN0 upper clamp), all other selected parts unchanged."
selected_sha256: 7558a4c1b80c8454c3c28f80b1ec99e8eae7c702f267dca98f15e08a5529474c
candidates_sha256: 1f258acd12e76c2e2d89cfae54eeeee58a81c6dbfd43945a10c1ed543a6924e0
```

## G2 re-approval after selected.csv format migration 2026-12-16

The operator approved the migrated BOM via the runtime question tool: `selected.csv`
now keeps only `ref,variant,rationale`; the approved selection facts are unchanged
and vendor/SKU/price/stock come from `candidates.csv`.

```yaml
gate: G2
approved: true
date: 2026-12-16
actor: operator
rationale: "Operator approved the format-only selected.csv migration to ref,variant,rationale with the approved selection unchanged; candidates.csv is the sourcing source."
selected_sha256: e35cc258cc6b1049e9f96969612dc46abd724ad424d09e155e1cb9e67eab86f1
candidates_sha256: 2d1169b8b7123cd193d06a101c46579026d0c96f1d01536da71db776ceac91d0
```

## G3 approval

The operator approved the regenerated schematic after the REQ-017 clamp change
and the unmirrored input connectors.

```yaml
gate: G3
approved: true
date: 2026-12-10
actor: operator
rationale: "Operator re-approved the schematic after the NT1 removal (single GND) and the J2 footprint alignment to the approved hoyutec_hyr_0142ar variant (local:BNC_HYR_0142AR); ERC, schematic geometry and GLib checks pass and the drawing reflects the single-D2 AIN0 clamp."
schematic_sha256: 3ca0d7a976b10b4071fc81526c8f3fb07e983659b68e25e696f6b6926d4633fc
netlist_sha256: a5dbd896027eac90e5a464a8778ef64b7150e277c603d03839d7d689581f6414
svg_sha256: 3f162af1fee00806723ce7eaee160a8a7cdd1b1135f8b30f301e155c79f3d21c
schematic_json_sha256: c78edc467d1468e5d8cc7bcdd9f881d055629a645db5a14207e58a01fd49ac0d
```

## RL0 placement/routing-loop decisions

The operator fixed the closed-loop scope for the Stage 5 placement/routing pilot
(`docs/plans/archive/pcb-routing-loop.md`). This is a scope decision, not a gate
approval.

```yaml
gate: RL0
approved: true
date: 2026-12-09
actor: operator
rationale: "Planar-only first: the loop searches a strictly single-layer route and stops for an operator decision before adding jumpers. Budget 20 placement variants x 15 routing attempts, about 30 minutes. On budget exhaustion: stop, report the best candidate and blocking nets, escalate; no silent two-layer/via/thin-track fallback."
board_size_mm: [42, 32]
jumper_policy: planar_only_escalate
max_variants: 20
attempts_per_variant: 15
max_runtime_s: 1800
on_exhaustion: stop_report_escalate
```

## RL7 rerun decisions

The operator reviewed the first real loop run (budget exhausted, not clean) and
fixed the follow-up scope. This is a scope decision, not a gate approval.

```yaml
gate: RL7
approved: true
date: 2026-12-09
actor: operator
rationale: "G3 netlist drift was investigated: design/netlist.net was a stale generated file (extra D1/D3/D4 from the pre-REQ-017 clamp) while the schematic hash still matches G3; regenerating from the unchanged schematic reproduces the G3-approved canonical netlist, so no schematic change and no re-approval. The inert inner parameter sweep means the search must move through placement variants: 1 attempt per placement, roughly 40 variants, 30 minutes. Stay at 42x32. The agent authors the guard-ring and star-tie copper as a single-layer topology step."
board_size_mm: [42, 32]
max_variants: 40
attempts_per_variant: 1
passes: [20]
max_attempts: 40
max_runtime_s: 1800
guard_ring_authoring: agent
g3_netlist_drift: stale_derived_netlist_regenerated_no_reapproval
on_exhaustion: stop_report_escalate
```

## RL9 two-sided escalation decisions

The operator approved automatic escalation from the planar (single-sided) search
to a two-copper-layer candidate when the planar budget is exhausted. This
supersedes the RL0 `jumper_policy: planar_only_escalate`; it is a scope decision,
not a gate approval — G5 stays human.

```yaml
gate: RL9
approved: true
date: 2026-12-09
actor: operator
rationale: "The planar search is bounded and evidence-backed but may leave a few nets unrouted on 42x32. Escalation keeps the best planar placement and permits B.Cu routing plus wire-link vias, minimizing via count with no fixed via cap. Components stay on the front; the back carries only traces. G5 remains human; promotion is never automatic."
supersedes: RL0.jumper_policy
trigger: planar_budget_exhausted
process: milled_two_sided
back_copper: signal
bcu_keepout: none
components: front_only
via_realization: wire_link_soldered_both_sides
max_vias: null
via_objective: minimize
report_vias_above: 8
escalation_max_runtime_s: 1800
escalation_max_attempts: 40
planar_shield: retain_on_planar
registration_datums: mounting_holes
mounting_holes: 4
mounting_hole_diameter_mm: 3.0
on_clean: promote_candidate_requires_G5
```

## Two-sided primary routing decision

The operator directed that time not be spent searching a planar route the design
cannot hold: use the second copper side and transition vias as the primary routing
mode, not only as a post-exhaustion escalation.

```yaml
gate: RL9
approved: true
date: 2026-12-09
actor: operator
decision: two_sided_primary
rationale: "A single-sided route cannot hold on 42x32 with the 0.5 mm-pitch parts; the operator chose to make the two-layer route (B.Cu + wire-link vias) the primary loop mode. The guard-ring topology is authored on F.Cu; G5 stays human."
supersedes: RL9.trigger_planar_budget_exhausted
process: milled_two_sided
back_copper: signal
components: front_only
via_realization: wire_link_soldered_both_sides
max_vias: null
via_objective: minimize
on_clean: promote_candidate_requires_G5
```

## G5 two-sided layout approval

The operator approved the routed two-sided layout and its rendered views.

```yaml
gate: G5
approved: true
date: 2026-12-10
actor: operator
rationale: "Operator approved the two-sided board after the routing loop produced a clean two-layer candidate with the fixed mechanical layout (J1 centered, J2 clear of mounting holes, J3 near R6), the I2C pull-up R3 between D2 and J1, R6 rotated 90 deg, plus guard ring, single ground tie and INV-022 mounting-hole clearance."
board_sha256: 9d26c03d52a9760c728b0ce67d52344432a885d5ded9473a6c619e94fa04e590
svg_sha256: 8cd4cf17e1d9afc420661990894370d83e676fafb072e659f0cb8fb5278398f8
constraints_sha256: 8e3ecb580174837bc2142c23d907eb68c3eab837f32224705eb9a07aa262212f
```

## Layout revision 2026-12-09: banana footprint, board height, guard-ring entry

Operator review of `design/board_top.svg`; these are design decisions, not gate
approvals (G5 remains human and must be re-approved for the new board hash).

```yaml
decisions:
  - id: LR-001
    date: 2026-12-09
    actor: operator
    topic: banana_footprint
    decision: "Remove pad 2 (the second hole) from J3; the Keystone 5754 banana is a single-pin jack."
    rationale: "The second hole rendered like a second socket and was declared only as a mechanical pad; the operator determined the part is single-pin, so the footprint, catalog variant and silk/courtyard now describe one pad."
  - id: LR-002
    date: 2026-12-09
    actor: operator
    topic: bnc_orientation
    decision: "Move J2 down so its center contact is on the same horizontal line as R4.1 (y=8.5 in the new frame), and move J3 down 1.46 mm so the BNC body clears it; shorten the board to 42 x 26.5 mm."
    rationale: "The BNC center pad, R4.1 and the top edge are now aligned; the input trace is shortened and the ~6 mm empty strip above the BNC is removed. The driven guard ring is closed and driven by VOUT_A (INV-020), so VIN_ELEC still enters the ring through a B.Cu via instead of a literal straight line."
  - id: LR-003
    date: 2026-12-09
    actor: operator
    topic: registration_holes
    decision: "Add four Ø3 NPTH corner mounting holes to the PCB/CAM at (2,2), (40,2), (2,24.5), (40,24.5)."
    rationale: "TS §4.2 makes the four corner holes the flip/registration datums for two-sided milling; they existed only as placement keepouts and were missing from the manufacturing board."
```

## Layout revision 2026-12-10: HYR-0142AR BNC, corner holes, J3 move

Operator review of the placement preview. Decisions only; G2/G3/G5 remain human
gates and must be re-approved after the BOM/schematic/board hashes change.

```yaml
decisions:
  - id: LR-004
    date: 2026-12-10
    actor: operator
    topic: registration_holes
    decision: "Move the four Ø3 NPTH mounting holes to the board corners at (2,2), (40,2), (2,20), (40,20); design/placement.yaml mounting_holes now matches."
    rationale: "The committed board had them inboard at (8,2)/(34,2)/(8,20)/(34,20); the operator wants the four datums at the corners of the 42x22 board. A 2 mm inset leaves a 0.5 mm wall to the straight edges; the rounded corner made by the outline tool must be checked at CAM."
  - id: LR-005
    date: 2026-12-10
    actor: operator
    topic: bnc_replacement
    decision: "Replace the on-hand Amphenol 112116 with Hoyutec HYR-0142AR (ChipDip 21560) right-angle PCB BNC: 2x Ø0.7 electrical holes at 2.54, 2x Ø1.8 mounting holes at 10.16, rows 5.08 apart; signal = Ø0.7 on the barrel axis, second Ø0.7 + both Ø1.8 tied to VG. Barrel overhangs the left edge; on 42x22 just enough room remains only after moving J3 to (24.5,16)."
    rationale: "Operator chose this PCB-mount BNC; the body (~12.5x14.7) fills the left analog zone, so the banana J3 (VG, buffered low-Z) moves out of the analog zone. Keep the board at 42x22 with the connector front overhanging."
  - id: REQ-018
    date: 2026-12-10
    actor: operator
    topic: bnc_insulator
    decision: "Accept HYR-0142AR although its datasheet does not state a PTFE insulator; verify high-Z leakage on the bench instead of enforcing TS 4.3 PTFE."
    rationale: "The datasheet gives no insulator material, so TS 4.3 'PTFE for low leakage' cannot be proven on paper. The operator accepts the part and adds a bench leakage/characterization check; this is a deliberate relaxation of TS 4.3 pending measurement."
  - id: MA-001
    date: 2026-12-10
    actor: operator
    topic: machine_drill
    decision: "Add a Ø1.8 mm drill to lib/machine/cnc3020/inventory.yaml for the BNC mounting holes."
    rationale: "The CNC3020 drill set had 0.3-1.2 and 3.0 mm only; the HYR-0142AR mounting posts need Ø1.8."
```

## Datasheet storage 2026-12-10

```yaml
decisions:
  - id: REQ-019
    date: 2026-12-10
    actor: operator
    topic: datasheet_storage
    decision: "Commit the HYR-0142AR vendor PDF into lib/components/hoyutec_hyr_0142ar/datasheets/ (HYR-0142AR.pdf, DOC061768213)."
    rationale: "Operator asked to keep the actual datasheet in the component database, not only the text provenance. This supersedes the earlier 'PDFs are not committed' convention for this part; the TI op-amp/ADC/reference PDFs stay text-only. TS 4.3 now cites REQ-018 for the accepted non-PTFE HYR-0142AR."
```

## Layout revision 2026-12-10: panel-mounted banana jack

Operator review of the banana connector. Decisions only; G2/G3/G5 remain human
gates and must be re-approved after the board/BOM change.

```yaml
decisions:
  - id: LR-006
    date: 2026-12-10
    actor: operator
    topic: banana_mounting
    decision: "The 4 mm banana jack J3 is mounted on the enclosure panel, not on the board. A wire runs from the panel jack to the board; the board carries only a round solder pad for that wire (hole Ø1.0 mm, pad Ø2.2 mm, annular ring 0.6 mm as on J1). The panel jack is not a board BOM item."
    rationale: "A PCB-mount banana jack is the wrong mechanical solution for the enclosure. The board only needs a wire terminal on VG, so J3 becomes a board-local pad (like the NT1 net tie) rather than a purchased board component."
```

## Ground topology 2026-12-10: remove NT1, one star-tie trace

Operator-directed change: remove the NT1 net-tie component and replace it with a
single copper trace joining the analog and digital ground. The two former nets
AGND and DGND are merged into one net `GND`; the analog and digital copper
islands are still joined at exactly one trace at the star point (TS §4.3). This
is a design change, not a gate approval.

```yaml
decisions:
  - id: LR-007
    date: 2026-12-10
    actor: operator
    topic: ground_tie
    decision: "Remove NT1 (net-tie component); merge AGND and DGND into one net GND and join the analog/digital copper islands with exactly one PCB trace at the star point."
    rationale: "The operator wants the star tie realized as a plain copper trace instead of a net-tie component. A bare trace cannot legally bridge two KiCad nets, so the nets are unified; the single-trace star point is preserved (one trace only, never more than one)."
    supersedes: []
```

Consequences:

- `spec/ts.md` §4.3 now states one common `GND` net joined by a single trace.
- `spec/invariants.yaml`: INV-007/011/014/017 reference `GND`; the separate
  INV-008 (VG vs DGND) is removed as redundant; INV-021 now checks that `GND` is
  a single connected copper island (the single-trace star tie is authored in
  layout).
- `design/schematic.kicad_sch` drops NT1 and exports `GND`; `design/netlist.net`,
  `design/schematic.svg` and `design/schematic.json` are regenerated.
- `design/placement.yaml` and `design/schematic_layout.yaml` no longer declare a
  tie component or the AGND/DGND rails.
- G1, G3 and G5 approvals are stale (invariants, schematic/netlist and board
  hashes change) and must be re-approved by the operator; the agent does not
  self-approve gates.

## Layout revision 2026-12-10: guard ring removed

Operator decision after a measured risk/reward comparison. The driven guard
ring around the high-impedance input node is removed to cut the number of
hand-soldered wire-link vias; the resulting high-Z leakage increase is accepted
pending bench verification.

```yaml
decisions:
  - id: REQ-019
    date: 2026-12-10
    actor: operator
    topic: guard_ring_removal
    decision: "Do not route the driven guard ring around the high-impedance input node. Accept the higher leakage risk, make cleaning and selective conformal coating mandatory, and verify high-Z leakage on the bench."
    rationale: "Controlled experiment on the accepted placement (accept4/v7) with one freerouting configuration: with the guard ring 17 vias and DRC clean; without it 9 vias and 0 unconnected. The ring itself carries no vias; it traps ~8 nets in its corridor and forces them onto B.Cu. Halving the wire-link count removes 8 drilled holes and 16 solder joints. The acceptance noise test shorts the input and cannot see high-Z leakage, so the reduced leakage margin is reclassified as a bench-verified risk (REQ-018/REQ-019)."
    supersedes: []
```

Consequences:

- `spec/ts.md` §2.5/§4.3/§2.12 no longer require the driven guard; the high-Z
  leakage target is verified on the bench instead of by layout.
- `spec/invariants.yaml`: INV-020 is retired (the id is not reused); the analog
  zone no longer reserves a guard-ring corridor.
- `design/placement.yaml`: the `ring:` block and the INV-020 hard rule are removed.
- Re-routing must reproduce a DRC-clean board; the G1 (invariant set) and G5
  (board hash) approvals are stale and must be re-approved by the operator. The
  agent does not self-approve gates.

## G1/G5 re-approval 2026-12-10: guard-ring-free 4-via topology

The operator accepted the guard-ring-free layout (REQ-019) after reviewing the
rendered top/bottom views. This re-approves the invariant set (INV-020 retired)
and the new routed board. Recorded at the operator's instruction; the agent did
not self-approve.

```yaml
gate: G1
approved: true
date: 2026-12-10
actor: operator
rationale: "Operator accepted the guard-ring-free topology (REQ-019); INV-020 is retired and the remaining invariants (single GND star tie, mounting-hole clearance) are unchanged."
invariants_sha256: 5c9b5f71b1a066dc29edd617e2360e49aca5a3e5f1a59b25c6b4753cea233a8a
invariants_md_sha256: 5facd4da73c4b1ed242d808e9b169166acf32a50e910e582367b65cbe26ad135
```

```yaml
gate: G5
approved: true
date: 2026-12-10
actor: operator
rationale: "Operator accepted the guard-ring-free two-sided layout: 4 wire-link vias, 0 DRC errors, 0 unconnected, single ground tie, at 0.5 mm edge clearance; R5 between U1 and D2/U3, R2/R7 horizontal in the C4/R1 row, circuit shifted toward the bottom edge, passives oriented by `pcb layout orient`."
board_sha256: de6665adc3eff07e6be142f0cfaeb0d366de64f475218461bc0a83e9f66b0992
svg_sha256: 3c3ce550352c7d458ef260521bdcd6a38114e17f6fad0c4307ef7f8ccbc2aa4e
constraints_sha256: 8e3ecb580174837bc2142c23d907eb68c3eab837f32224705eb9a07aa262212f
```

## C0 decision 2026-12-11: canonical circuit source (`design/circuit.yaml`)

Operator decisions for Phase C0 of `docs/plans/archive/canonical-circuit-source.md` §6.3,
recorded before any SSOT-flip code. These are architecture decisions, not gate
approvals; G1/G3 re-approval happens after the C5 migration.

```yaml
decisions:
  - id: C0-001
    date: 2026-12-11
    actor: operator
    topic: circuit_ssot_flip
    decision: "design/circuit.yaml becomes the authored topology source; design/schematic.kicad_sch becomes a generated consumer."
    rationale: "Operator confirmed the SSOT flip from docs/plans/archive/canonical-circuit-source.md §6.3; README Stage 3 and docs/specs/schematic_generation.md §1 are amended accordingly."
  - id: C0-002
    date: 2026-12-11
    actor: operator
    topic: schematic_artifact_class
    decision: "Keep the generated design/schematic.kicad_sch committed with a drift check."
    rationale: "Committed so G3 can diff it and humans can open it; pcb circuit check rejects divergence from circuit.yaml."
  - id: C0-003
    date: 2026-12-11
    actor: operator
    topic: catalog_authority
    decision: "Values, footprints and pin maps come from lib/components/ via variant ids; circuit.yaml carries only board-local declarations and explicit overrides."
    rationale: "One SSOT: the schema must not copy catalog-owned facts."
  - id: C0-004
    date: 2026-12-11
    actor: operator
    topic: approval_impact
    decision: "G1/G3 hashes change and must be re-approved by the operator after migration; G2 is unaffected because sourcing stays in the BOM."
    rationale: "The agent never self-approves; the operator re-approves G1/G3 at C5/C7."
  - id: C0-005
    date: 2026-12-11
    actor: operator
    topic: edit_command_scope
    decision: "First-cut edit commands: ref remove, ref add, net merge/split/rename. The refdes sweep reports needed changes to placement.yaml, schematic_layout.yaml, board.yaml and BOM; it does not write them."
    rationale: "Operator chose report-only over auto-apply; a human/agent applies the shown diff."
```

## C5 migration 2026-12-11: canonical circuit source

Migrated `ph_orp_ise` to `design/circuit.yaml` (Phase C5 of
`docs/plans/archive/canonical-circuit-source.md`). Evidence:

- `design/circuit.yaml` reproduces the canonical topology exactly: 20 parts,
  13 connected nets, identical component/pin partition and net names. The
  exported netlist topology hash is unchanged from the prior G3 approval
  (`a5dbd896…`), so the migration is a source-of-truth change, not a topology
  change.
- `pcb circuit check` passes: the committed schematic, netlist, SVG and sidecar
  are reproducible from `circuit.yaml`, and every part resolves to a selected
  BOM variant or declared local part.
- G3 sub-checks (G-Lib, ERC, wire connectivity, schematic geometry, netlist
  invariants, round-trip) pass. The regenerated drawing changes because the
  C3 generator now uses catalog value labels and binds each `PWR_FLAG` to its
  rail net instead of an isolated anchor.

Human approval of the regenerated drawing:

```yaml
gate: G3
approved: true
date: 2026-12-11
actor: operator
rationale: "Operator approved the C5-migrated schematic: circuit.yaml is the authored topology source, the netlist topology hash is unchanged, and the regenerated drawing uses catalog values with PWR_FLAGs bound to their rails; G-Lib, ERC, geometry and netlist invariants pass."
schematic_sha256: 9d32ce10f5e249d95bcacc730559a48c15c22f3307ce68c17bcd15e4e1c56460
netlist_sha256: a5dbd896027eac90e5a464a8778ef64b7150e277c603d03839d7d689581f6414
svg_sha256: d80e3d055bf865e095c07829cdf675d1622ce380b19c205eae0d7383e7a6a26e
schematic_json_sha256: fca0375142e0762a0239001015a536fb25bcc571ad0d035598afc84a26e247c9
```

## C7 acceptance 2026-12-11: canonical circuit source rollout

Acceptance run for Phase C7 of `docs/plans/archive/canonical-circuit-source.md`. This is
gate evidence, not a new approval: the C5 G3 approval and the G5 approval already
cover the current artifacts, which are unchanged since C5 except for the
report-only C7 gate re-runs.

- G1 invariants: PASS (approved 2026-12-10; `invariants_sha256=5c9b5f71…`,
  `invariants_md_sha256=5facd4da…`).
- G-Lib and G3: PASS (approved 2026-12-11; G3 `schematic_sha256=9d32ce10…`,
  `netlist_sha256=a5dbd896…`, `svg_sha256=d80e3d05…`,
  `schematic_json_sha256=fca03751…`).
- G-Parity: PASS (`board_sha256=de6665ad…`, `netlist_sha256=a5dbd896…`); the run
  refreshed `reports/parity_report.md`, whose schematic hash was stale from the
  C5 regeneration.
- G5 layout/DRC: PASS (approved 2026-12-10; `board_sha256=de6665ad…`,
  `constraints_sha256=8e3ecb58…`, `svg_sha256=3c3ce550…`).
- `pcb circuit check`: PASS (20 parts, 13 nets; committed schematic, netlist, SVG
  and sidecar reproducible from `design/circuit.yaml`).

The edit surface is `design/circuit.yaml` through `pcb circuit ref add|remove`
and `pcb circuit net merge|split|rename`; `design/schematic.kicad_sch` and
`design/netlist.net` are generated and must not be hand-edited.

## G5 re-approval 2026-12-11: 2-via topology

Operator selected the 2-via routed candidate and instructed promotion. Recorded
at the operator's instruction; the agent did not self-approve. The candidate was
routed on the R2/C2-aligned placement with a 0.7 mm inset DSN boundary so
Freerouting honors the 0.5 mm copper-to-edge clearance instead of hugging the
outline.

```yaml
gate: G5
approved: true
date: 2026-12-11
actor: operator
rationale: "Operator accepted the promoted 2-via layout: 0 DRC errors, 0 unconnected, single GND star tie and mounting-hole clearance invariants pass. Placement: R2 aligned under U2 and C2 under U1 (x=19.0); R6 at (19.4,2.5) horizontal; C6 shifted left to x=32.4 with R7 between C6 and J1 on y=16.5; R4/C3/C1/C4 aligned at x=13.5 and C4 flipped to 0 deg; R1 at 270 deg. Two wire-link vias remain."
board_sha256: ba3968e7a89862e84dea44f1255316630b1c361605c471e264e859c3abc9be4a
svg_sha256: a2b0f50009647fe8b588186318f82cfd7177d7ca20336ee5b3d0843b962fb352
constraints_sha256: 8e3ecb580174837bc2142c23d907eb68c3eab837f32224705eb9a07aa262212f
```

## Routing quality plan Q0 2026-12-11: scope decisions

Decisions for `docs/plans/pcb-routing-quality.md`, captured via the Question Tool
and recorded at the operator's instruction. They are scope decisions, not gate
approvals; the hard gates and human approvals are unchanged.

```yaml
decisions:
  - id: QD-1
    date: 2026-12-11
    actor: operator
    topic: routing_quality_scope
    decision: "First cut covers post-route geometry cleanup, correct DSN construction and bend/via-aware placement; a bespoke global router is a separate future plan."
    rationale: "These three changes remove the observed waste (doglegs/loops, edge-hugging, via/annular mismatch, placement scores that do not predict routing) without redefining any gate. A global router is a much larger, separable effort."
  - id: QD-2
    date: 2026-12-11
    actor: operator
    topic: routing_quality_gate
    decision: "Quality metrics (bends, detour_ratio, cycles, reversals) are advisory in the commit gate; DRC, G-Parity, invariants and human G5 keep their current hard meaning."
    rationale: "The operator wants the metrics visible for review without turning routing aesthetics into a fail-closed mechanism; real correctness stays enforced by the existing deterministic gates."
  - id: QD-3
    date: 2026-12-11
    actor: operator
    topic: optimizer_invocation
    decision: "The post-route optimizer runs automatically inside pcb layout route and pcb layout loop before scoring/verdict; it never auto-promotes a board."
    rationale: "Quality must be improved on every routed candidate, not only when a human remembers a separate command; promotion and G5 stay explicit human actions."
  - id: QD-4
    date: 2026-12-11
    actor: operator
    topic: optimizer_authority
    decision: "The optimizer may merge/straighten segments, relocate vias and move a segment between F.Cu and B.Cu, provided DRC/parity/invariants remain clean."
    rationale: "Via count is a first-class cost (hand-soldered wire links); limiting the optimizer to segment geometry would leave avoidable vias and bends."
  - id: QD-5
    date: 2026-12-11
    actor: operator
    topic: placement_search
    decision: "Placement scoring becomes bend/via-aware and gains bounded local x/y shifts; top-K candidates are verified by real routing."
    rationale: "A single passive orientation flip changed the routed result from 4 to 2 vias, which the current HPWL/MST-crossing proxy cannot see; real routing must arbitrate the top candidates."
  - id: QD-6
    date: 2026-12-11
    actor: operator
    topic: search_diversity
    decision: "Structural variation (net/pad order, via cost, layer preference) is allowed and recorded as a seed/config hash so a run is reproducible."
    rationale: "Freerouting is deterministic for a given DSN; six varied passes/threads produced an identical board, so diversity must come from the inputs, not from retries."
  - id: QD-7
    date: 2026-12-11
    actor: operator
    topic: global_router
    decision: "A bespoke global router and via-minimization solver are out of scope for this plan and get a separate future plan."
    rationale: "Keeps the first cut bounded and testable; the cleanup/DSN/placement changes already target the measured defects."
  - id: QD-8
    date: 2026-12-11
    actor: operator
    topic: metrics_defaults_baseline
    decision: "detour_ratio > 1.5 is flagged; the optimizer never emits same-net cycles or immediate ~180 degree reversals; the promoted 2-via board is the regression baseline (vias <= 2, DRC clean, length and detour not worse)."
    rationale: "Gives concrete, reproducible acceptance numbers without making them a hard gate (QD-2)."
```

Resolution note: QD-2 (advisory commit gate) and QD-8 (no cycles/reversals)
coexist: the absence of cycles/reversals is a safety invariant of the optimizer's
own output and an advisory finding in the gate, not a new hard gate. The agent
records these decisions at operator instruction and does not self-approve any
gate.

## BNC drill pattern 2026-12-11: datasheet back-side view

```yaml
decisions:
  - id: LR-006
    date: 2026-12-11
    actor: operator
    topic: bnc_drill_mirror
    decision: "Mirror the two Ø0.7 signal holes of J2: the shield pin must sit below the centre (barrel-axis) pin, not above it. The HYR-0142AR 'PCB HOLE' drawing is viewed from the board's back side."
    rationale: "The committed J2 footprint had the shielding Ø0.7 hole above the centre hole because the back-side view was not mirrored. Only the signal pair is mirrored: the centre Ø0.7 stays on the barrel axis, the shielding Ø0.7 moves from (0,-2.54) to (0,+2.54) in footprint coordinates; the Ø1.8 mounting posts (symmetric about the axis) and the left-edge barrel overhang are unchanged. The VG B.Cu branch is re-routed to the new hole; DRC is 0 errors / 0 unconnected. G5 must be re-approved because the board hash changed."
```

## Routing quality plan Q5 2026-12-12: promote the 2-via orient candidate

Operator accepted the best routing-quality candidate and instructed promotion
and a single commit. The candidate is the committed placement with C2 and C6
flipped to 0 deg and R1 to 90 deg; it re-exports the BNC drill mirror change and
routes to 2 wire-link vias at 297.398 mm with 0 DRC errors and 0 unconnected.
Recorded at the operator's explicit acceptance; the agent did not self-approve.

```yaml
gate: G5
approved: true
date: 2026-12-12
actor: operator
rationale: "Operator accepted and promoted the 2-via candidate: C2 and C6 at 0 deg, R1 at 90 deg, R6 at (19.4,2.5); 2 wire-link vias, 297.398 mm copper, 0 DRC errors, 0 unconnected, star-tie and mounting-hole invariants pass. The promoted board also folds in the 2026-12-11 BNC drill-mirror change that was committed without a G5 re-approval."
board_sha256: 860c23b420970fa58115251b1f56fddede178574e7a115b205c8305190216c93
svg_sha256: 23a5982131ce5e73a83391bf1c9cadbb7261f04e6a85c3470c4969d22271b56a
constraints_sha256: 8e3ecb580174837bc2142c23d907eb68c3eab837f32224705eb9a07aa262212f
```

## G5 g20 promotion 2026-12-13

Operator accepted candidate `g20` from the placement and routing search and
instructed promotion. The candidate is re-routed under the increased pad-to-trace
clearance; it routes to 7 wire-link vias at 344.620 mm, 112 bends, detour 0.964,
0 DRC errors and 0 unconnected, with one GND net, no `#TIE`, one star-tie bridge
and the layout invariants passing. Recorded at the operator's explicit acceptance;
the agent did not self-approve.

```yaml
gate: G5
approved: true
date: 2026-12-13
actor: operator
rationale: "Operator accepted candidate g20 and instructed promotion. It routes to 7 wire-link vias at 344.620 mm copper, 112 bends, detour 0.964, 0 DRC errors, 0 unconnected, with a single GND net, one star-tie bridge, no #TIE and all layout invariants passing. The earlier 2-via baseline is unreachable under the increased pad-to-trace clearance; this is the best vias-then-length candidate found."
board_sha256: ad77dffbc5098ab782fe6da14d0fdbea4343133739e2a13868ba78e811a6dd32
svg_sha256: d7ca7538685496f2cbff04c49f12d15587ead1a994b3a0f519ea6b4f39c406fe
constraints_sha256: 8e3ecb580174837bc2142c23d907eb68c3eab837f32224705eb9a07aa262212f
```

## Schematic layout L6 2026-12-12: strict drawing gates

Operator chose the drawing-gate thresholds for the L6 phase. BEND-01 is hard at
`<= 2` with no per-net exceptions; SEG-01, JOG-01, COLLIN-01 and ALIGN-01 are hard
at `0`, and ROUTE-01 requires every net routed. The thresholds live in
`design/schematic_layout.yaml` under `quality.bend_max`. The agent recorded the
decision and did not self-approve any gate: with this threshold the current board
fails `BEND-01` on `VOUT_A` (5 bends) and `VG` (7 bends), which is reported as a
blocked acceptance, not waived.

```yaml
decisions:
  - id: LR-007
    date: 2026-12-12
    actor: operator
    topic: schematic_drawing_gate_thresholds
    decision: "BEND-01 hard at <=2 bends per signal net, no exceptions. SEG/JOG/COLLIN/ALIGN hard at 0; ROUTE all nets routed."
    rationale: "The operator chose the strict budget over documented per-net waivers. The board therefore fails the gate on the two feedback nets until a symbol/topology change or a labelled no-wire form removes their wrap; the failure is recorded, not silently downgraded."
```

**Superseded 2026-12-13 by LR-008.** The operator relaxed the strict no-exception
budget within reason: the two feedback nets keep documented per-net limits, and all
other drawing gates stay strict.

```yaml
decisions:
  - id: LR-008
    date: 2026-12-13
    actor: operator
    topic: schematic_drawing_gate_thresholds
    decision: "BEND-01 defaults to <=2 bends per signal net; accept the recorded exceptions VG<=7 and VOUT_A<=5 because the op-amp feedback nets wrap the body with at least four corners. SEG/JOG/COLLIN/ALIGN stay hard at 0; ROUTE all nets routed."
    rationale: "Operator relaxed the strict budget within reason: the two feedback nets cannot meet <=2 without a symbol/topology change, and the exceptions match the golden reference. Every other drawing gate remains strict, with no further waivers."
    supersedes: [LR-007]
```

## G1 approval 2026-12-13

```yaml
gate: G1
approved: true
date: 2026-12-13
actor: operator
rationale: "Operator added the 1 mm copper-to-mounting-hole clearance (INV-022, now covering tracks, pads and vias) and approved the regenerated invariant checklist before re-running G3 and the routing loop."
invariants_sha256: 018552cdb14cebfbae4f43c4b7675a7acd8f47d90df73adf288f0b72a92a37f9
invariants_md_sha256: 0a38a0d406a723fe17f5b6dded54fc665193b2dbbc60a0b2eb4992770d11d39e
```

## G3 approval 2026-12-13

```yaml
gate: G3
approved: true
date: 2026-12-13
actor: operator
rationale: "Operator approved the current schematic after the bend-layout L4/L5 work, with BEND-01 relaxed per LR-008 (VG<=7, VOUT_A<=5) and all other drawing gates strict; G-Lib, ERC and geometry pass."
schematic_sha256: d68b7950b696282c3e2d6b5eb5351ef76fb559133cc501da2573c4fc8958c145
netlist_sha256: a5dbd896027eac90e5a464a8778ef64b7150e277c603d03839d7d689581f6414
svg_sha256: fd35c6024e40c5f97c71aa2ddcd5e018b7b7d59a620e37b642f7c219423b5d56
schematic_json_sha256: fca0375142e0762a0239001015a536fb25bcc571ad0d035598afc84a26e247c9
```

## Routing tie and parallelism 2026-12-13

The router choice (Freerouting), the DSN-only single-GND-tie split with the
`INV-021` boundary, deterministic parallel attempts and the SES cache are recorded
in `docs/adr/0005-routing-tie-parallelism.md`. Operator decisions Q1..Q5
(2026-12-13): Q1=A activate the boundary (re-approved for G1 on 2026-12-13, below), Q2=B
bends flag-only, Q3=A best clean in batch, Q4=A workers 3 loop / 1 CI, Q5=A new
ADR. This log does not restate the ADR.

## G1 approval 2026-12-13: INV-021 boundary

```yaml
gate: G1
approved: true
date: 2026-12-13
actor: operator
rationale: "Operator activated the TASK-9 boundary on INV-021 (x = 24.0 mm, range 0.5..21.5 mm, exactly one GND crossing) after the TASK-8 loop evidence; the committed and keep candidates cross once, while multi-crossing candidates are rejected."
invariants_sha256: 1e467392e437e33e2ed692a75886bfee9f22c8ecd847a0af920e610728d847c0
invariants_md_sha256: 6663647b1716b7989c26412b7c342dabb028bca2aa71c751862e9bd844045cf6
```

## G5 re-approval 2026-12-13: isolation V-bit 25°

Operator replaced the physical isolation V-bit with a 25° / 0.1 mm tip tool (was
20°). The derived effective isolation diameter and clearance grow from 0.142318 mm
to 0.153207 mm. G5 was re-run under the new constraints: G-Lib, parity, effective
minima, layout invariants and DRC all pass (0 DRC errors, 0 unconnected). Recorded
at the operator's explicit approval; the agent did not self-approve.

```yaml
gate: G5
approved: true
date: 2026-12-13
actor: operator
rationale: "Operator replaced the isolation V-bit with 25 deg / 0.1 mm tip and instructed regeneration. Re-derived constraints give a 0.153207 mm effective isolation diameter; G-Lib, parity, effective minima, layout invariants and DRC pass with 0 errors and 0 unconnected. No layout change; only the tool geometry and constraints hash changed."
board_sha256: ad77dffbc5098ab782fe6da14d0fdbea4343133739e2a13868ba78e811a6dd32
svg_sha256: d7ca7538685496f2cbff04c49f12d15587ead1a994b3a0f519ea6b4f39c406fe
constraints_sha256: eee037c02067485d8bc20b3e7865f6bf65d09149202f2cca35bc0e925645a670
```

## G5 re-approval 2026-12-14: outline expanded 1 mm

Operator instructed expanding the outline outward by ~1 mm so the Ø2 contour
endmill no longer clips the Ø3 registration holes, accepting a larger board
(44 × 24 mm). `design/placement.yaml` gained `outline_margin_mm: 1.0`; the board
Edge.Cuts rectangle moved to (-1,-1)..(43,23) with no footprint, hole or routing
change. G5 re-run: G-Lib, parity, effective minima, layout invariants and DRC
pass. Recorded at the operator's explicit instruction.

```yaml
gate: G5
approved: true
date: 2026-12-14
actor: operator
rationale: "Operator instructed expanding the outline by ~1 mm outward to clear the Ø2 outline cut from the four Ø3 registration holes; board becomes 44 x 24 mm with mounting holes and layout unchanged. G5 passes with 0 DRC errors."
board_sha256: dce3473021c5db3f2be222915df1e57bfc6cc77ac307d1c6be23acb421ff26c4
svg_sha256: 2fa3508898cd1906834b53d4d8f07b9c9a6cb29f0107b1717f19a5c7c54b5ae2
constraints_sha256: eee037c02067485d8bc20b3e7865f6bf65d09149202f2cca35bc0e925645a670
```

## BNC drill pattern 2026-12-15: swap mounting and electrical rows

Operator review of the J2 footprint against the HYR-0142AR datasheet: the Ø1.8
mounting posts must sit nearest the board edge and the Ø0.7 electrical pins
toward the component side. The earlier layout had the electrical row nearest the
edge, i.e. the drill pattern was read with the rows reversed. J2 stays anchored
at (3.5, 11); the two pad rows are swapped by mirroring the footprint pads about
x = 2.54.

A full re-route is not possible under the current 25° V-bit: U3 (ADS1115,
VSSOP-10) pads sit at 0.5 mm pitch, below the 0.506 mm escape pitch
(`min_width 0.2 + 2 x min_clearance 0.153207`), so `pcb layout loop` fails
preflight and `route`/`orient-exhaustive` leave the U3 nets unrouted. The
operator chose the local BNC re-route: keep the swapped footprint and the
known-good rest of the board (U3 fanout preserved), and rework only the VG and
VIN_ELEC copper to the moved pads. Evidence: DRC 0 errors / 0 unconnected,
G-Parity PASS, G1 invariants PASS. G5 re-approval is a human gate and is pending.

```yaml
decisions:
  - id: LR-007
    date: 2026-12-15
    actor: operator
    topic: bnc_drill_rows
    decision: "Swap the J2 HYR-0142AR electrical and mounting rows: the Ø1.8 mounting posts are the row nearest the board edge, the Ø0.7 electrical pins are the inboard row toward the analog components. J2 position stays (3.5, 11); pads are mirrored about footprint x = 2.54. Restore connectivity with a local VG/VIN_ELEC re-route; keep the existing U3 fanout and the rest of the board."
    rationale: "The committed drill pattern placed the electrical row at the edge and the mounting posts inboard, reversed relative to the datasheet. The two groups are distinct in the PCB HOLE drawing (2xØ0.7 at 2.54, 2xØ1.8 at 10.16, rows 5.08 apart) and the operator confirmed the mounting row belongs at the edge. The footprint stays congruent to the datasheet pattern (row spacing 5.08, 2.54 pitch on the electrical pair, 10.16 on the mounting pair); only the row order changes. A full re-route is blocked because U3's 0.5 mm pad pitch is below the 0.506 mm escape pitch required by the 25 deg V-bit; the operator chose the local BNC re-route to preserve the grandfathered U3 copper. G5 must be re-approved by the operator."
```

Local re-route evidence (G5 approval pending; the agent did not self-approve):
board_sha256 `c3ee1ce856c5bcde8c44640adbd1b4323447bceb627c9500f111b67d0df8dd3e`,
top-svg_sha256 `592ca614b1b888808ff89a9e81845cba63ee64b616f0de030899e5a282d19a14`,
constraints_sha256 `eee037c02067485d8bc20b3e7865f6bf65d09149202f2cca35bc0e925645a670`;
DRC 0 errors / 0 unconnected, G-Parity PASS, G1 invariants PASS. The J2 SHELL (VG)
F.Cu trace joins the trunk at the moved pad without the old U-turn
(349.203 -> 341.902 mm, detour ratio 0.970).

## Trace width 2026-12-15: 0.30 mm @ 0.153207 mm clearance

Operator asked to widen traces so a worn isolation bit does not damage thin
copper and chose 0.30 mm at the 25° V-bit's physical gap (0.153207 mm). This
supersedes the 0.2 mm minimum. Experiment on the real router (isolated copies)
gave the feasible envelope `w + gap ≲ 0.45 mm` at U3 (0.5 mm pitch): 0.25@0.20
and 0.30@0.153 route clean; 0.30@0.20, 0.25@0.25 and all 0.35+ leave nets
unrouted. 0.5 mm is physically impossible without a coarser U3 package.

Risk on record: 0.153207 mm is exactly the bit's effective diameter, so there is
no registration/wear margin; a worn or offset bit will thin the 0.30 mm traces.
This was the operator's explicit choice.

```yaml
decisions:
  - id: LR-008
    date: 2026-12-15
    actor: operator
    topic: trace_width
    decision: "Set the board minimum/design track width to 0.30 mm and the design clearance to 0.153207 mm, then fully re-route. The GND star-tie bridge is 0.30 mm as well."
    rationale: "Operator wants wider traces so a worn 25 deg V-bit does not damage thin copper. Experiment on the real router gives a clean route only when w+gap <= ~0.45 mm at U3's 0.5 mm pitch; 0.30 mm at the 0.153207 mm physical bit gap routes clean (0 DRC errors, 0 unconnected) while 0.35 mm and above leave U3 nets unrouted. 0.153207 mm is the bit's effective diameter, so there is zero registration/wear margin; accepted by the operator."
```

Trace-width evidence (G5 approval pending; the agent did not self-approve):
board_sha256 `f40525abf766fa18a086901670829d7eaccf714b29ad139483dca7f12a549b79`,
top-svg_sha256 `39cdbf0d29e97c09f4b521f07bec26c60a0374bdfc60fe66fffd4f28cb2c6364`,
constraints_sha256 `eee037c02067485d8bc20b3e7865f6bf65d09149202f2cca35bc0e925645a670`;
165 of 165 segments are 0.30 mm, 15 wire-link vias, copper 347.929 mm, DRC
0 errors / 0 unconnected, G-Parity PASS, G1 invariants PASS. Project rules now
carry min_track_width/track_width 0.3 and min_clearance/netclass clearance
0.153207. `design/board.kicad_pro` is generated by `pcb machine derive`; the 0.30 mm width is
supplied by the board manifest override `min_track_width_mm: 0.30` and the tie-bridge
generator consumes the same effective width.

## G5 approval 2026-12-15: 0.30 mm re-route

Operator explicitly approved the LR-008 0.30 mm routing ("I approve the new
routing; promote and commit"). Recorded at the operator's instruction; the agent
did not self-approve.

```yaml
gate: G5
approved: true
date: 2026-12-15
actor: operator
rationale: "Operator approved the LR-008 0.30 mm re-route: 165 of 165 segments at 0.30 mm, one GND star tie at 0.30 mm, 15 wire-link vias, 0 DRC errors / 0 unconnected, G-Parity and G1 pass. Operator accepted the zero registration/wear margin at the 0.153207 mm (25 deg V-bit) gap."
board_sha256: f40525abf766fa18a086901670829d7eaccf714b29ad139483dca7f12a549b79
svg_sha256: 39cdbf0d29e97c09f4b521f07bec26c60a0374bdfc60fe66fffd4f28cb2c6364
constraints_sha256: eee037c02067485d8bc20b3e7865f6bf65d09149202f2cca35bc0e925645a670
```

## G3 approval 2026-12-31: copperhead schematic

Operator approved the current copperhead-generated schematic via the Question
Tool; recorded at the operator's instruction, the agent did not self-approve.

```yaml
gate: G3
approved: true
date: 2026-12-31
actor: operator
rationale: "Operator approved the copperhead-migrated schematic and its generated netlist, SVG and sidecar after G3 deterministic checks passed; approvals were required before regenerating the board G-code."
schematic_sha256: 350160a493140b6f1e71f79747b276013852e32b1ba0d12c5b2ed8249dfa4baa
netlist_sha256: a5dbd896027eac90e5a464a8778ef64b7150e277c603d03839d7d689581f6414
svg_sha256: 0bb77e6118ab3b1ed148db99aa33ced7148fc32b347e090aa8c2386e2b9e7a30
schematic_json_sha256: e1dc2974d1e2c1692a01f24d2aafe5c829b530dee391bbd6a8e3eebf5b30821a
```

## G5 approval 2026-12-31: current derived constraints

Operator approved re-recording G5 for the unchanged G5-approved board layout
under the current derived-constraints hash via the Question Tool; recorded at
the operator's instruction, the agent did not self-approve.

```yaml
gate: G5
approved: true
date: 2026-12-31
actor: operator
rationale: "Operator approved the current G5 artifact set: design/board.kicad_pcb is unchanged at the previously approved hash and the derived constraints differ only because the harness now emits effective minima fields (min_track_width_override_mm, effective_*), regenerating the constraints hash."
board_sha256: f40525abf766fa18a086901670829d7eaccf714b29ad139483dca7f12a549b79
svg_sha256: 39cdbf0d29e97c09f4b521f07bec26c60a0374bdfc60fe66fffd4f28cb2c6364
constraints_sha256: 06a74ccf57cf37fddcc63ad18bf261e6cce445266892cec7d930815cd0ed540c
```



## G2 approval 2026-12-31: C7 X7R BOM

Operator approved the C7 BOM change via the Question Tool: C7 uses on-hand
X7R 0805 `cc0805krx7r9bb104` with committed datasheet and extracted parameters.
Recorded at the operator's instruction; the agent did not self-approve.

```yaml
gate: G2
approved: true
date: 2026-12-31
actor: operator
rationale: "Operator approved the BOM after adding C7 = 100 nF X7R 0805 (cc0805krx7r9bb104, on hand stock 1); selected.csv and candidates.csv updated with datasheet/params provenance."
selected_sha256: dd4872787d93892f94034e9e8d157935ca73ef6c1b768dda42be330c0d420f8d
candidates_sha256: 08a39b0392daf7e03c65ed3d3535bc98b5d399e2fd1ea37c4d15e04b1ad2ad9b
```

## G3 approval 2026-12-31: C7 AIN0-AIN1 filter

Operator approved the regenerated schematic with C7 between AIN0 and AIN1 via
the Question Tool; recorded at the operator's instruction, the agent did not
self-approve.

```yaml
gate: G3
approved: true
date: 2026-12-31
actor: operator
rationale: "Operator approved the schematic after adding C7 100 nF between AIN0 and AIN1; deterministic ERC, geometry and drawing checks pass."
schematic_sha256: b2a2606e48b268a8584b5606e7d39f7df4f0215cbfb294ab9ecdc75ac582dd7e
netlist_sha256: a2884ab20e412ee2801cc08da5ea6dd31386d98f2f1fef13bbc135a1e0c4b403
svg_sha256: 5f53a50923ec2d466ccbcace864924f6b688f6914ba400db8dcc523c52894a26
schematic_json_sha256: 6c44da01339f163d5d5a726434793e127897a619d06275714656eb1da081556a
```

## G2 approval 2026-12-31: LMC6062AIMX BOM

Operator approved the LMC6062AIMX replacement and on-hand sourcing via the
runtime Question Tool. Recorded at the operator's instruction; the agent did
not self-approve.

```yaml
gate: G2
approved: true
date: 2026-12-31
actor: operator
rationale: "Operator approved the LMC6062AIMX op-amp replacement after TS §2.5 relaxation to >=10 TΩ and confirmed the part is on hand; selected/candidates CSVs updated."
selected_sha256: ba2ac8f912138a3d6114d8667459cbe94a46aa068115966d74d6b75762525e99
candidates_sha256: 4866445f724183e8282c22498f4b117ec39c5ab14a485cb637e098855b9f0335
```

## G3 approval 2026-12-31: LMC6062AIMX schematic

Operator approved the regenerated schematic with U1 changed to
LMC6062AIMX/NOPB via the runtime Question Tool. Recorded at the operator's
instruction; the agent did not self-approve.

```yaml
gate: G3
approved: true
date: 2026-12-31
actor: operator
rationale: "Operator approved the LMC6062AIMX schematic replacement; deterministic ERC, geometry, drawing and G-Lib checks pass."
schematic_sha256: 54f9102a8f4a2f60e239b265ec45991b49bc6f1914b3297450e7dfa7f27d25c3
netlist_sha256: a2884ab20e412ee2801cc08da5ea6dd31386d98f2f1fef13bbc135a1e0c4b403
svg_sha256: 224f2576dc58a4ffa09033f17623cbd9ad8dadd65decd3076da0bd21ce941872
schematic_json_sha256: 04872eb00e63a8f705470597e4cb1b19fad2e9deabdefee807d9d14518dad7b7
```

## G5 approval 2026-12-31: keep_p60_seq_opt24 routing candidate

Operator approved the `keep_p60_seq_opt24` routing candidate (14 vias,
345.663 mm copper, 104 bends, 0 DRC errors / 0 unconnected, G-Parity and G1
layout invariants pass) after reviewing the five rendered candidates. Promoted
from `output/routing-loop/20261231-100014-finalists/candidates/keep_p60_seq_opt24.kicad_pcb`;
recorded at the operator's instruction, the agent did not self-approve.
Bottom review image hash: `17cb88adf136f2e0554d6ec1d9afe3f50dd28a3aa701b6bb6f4b531edd8e7c78`.

```yaml
gate: G5
approved: true
date: 2026-12-31
actor: operator
rationale: "Operator approved keep_p60_seq_opt24 (14 vias, 345.663 mm copper, 104 bends) as the promoted layout; G-Parity and layout invariants pass, 0 DRC errors, 0 unconnected, and all 67 DRC warnings are justified for the milled two-sided process."
board_sha256: 45dc03e688eebf18dea747f326143d5270cef0a7cd39408d171243ca5add3220
svg_sha256: 9ab9f5413ff5bdbf742107e1872da79a316e655b94afcaae9aaff24e9d669e48
constraints_sha256: 06a74ccf57cf37fddcc63ad18bf261e6cce445266892cec7d930815cd0ed540c
```
