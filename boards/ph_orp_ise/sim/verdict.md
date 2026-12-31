# G4 simulation verdict

- board: ph_orp_ise
- gate: G4
- verdict: PASS
- testbench: sim/testbench.sp
- schematic_sha256: 54f9102a8f4a2f60e239b265ec45991b49bc6f1914b3297450e7dfa7f27d25c3
- netlist_sha256: a2884ab20e412ee2801cc08da5ea6dd31386d98f2f1fef13bbc135a1e0c4b403
- testbench_sha256: 2fd17eaaacb7531fd1bff9a7747d1e1eb2e3344b5a823559d701785628c3eccf

| id | statement | analysis | measure | measured | min | max | unit | result |
|---|---|---|---|---|---|---|---|---|
| SIM-001 | Quiescent AIN0 sits at VG within the reference/divider/offset budget | dc | vain0_zero | 1.25001 | 1.24 | 1.26 | V | PASS |
| SIM-002 | Differential output is zero at Vin=0 within the two-buffer offset budget | dc | vdiff_zero | 9.877019e-06 | -0.001 | 0.001 | V | PASS |
| SIM-003 | Input-referred analog noise (0.1-10 Hz, ADC excluded) stays within budget | noise | inoise_rms | 4.06312e-07 | - | 5e-06 | V | PASS |
| SIM-004 | At +1 V input, AIN0 stays in the 0.25-2.25 V window | dc | vain0_pos | 2.25001 | 2.24 | 2.26 | V | PASS |
| SIM-005 | At -1 V input, AIN0 stays in the 0.25-2.25 V window | dc | vain0_neg | 0.2500099 | 0.24 | 0.26 | V | PASS |
| SIM-006 | Differential gain is unity at +1 V input | dc | vdiff_pos | 1.00001 | 0.999 | 1.001 | V | PASS |
| SIM-007 | Differential gain is unity at -1 V input | dc | vdiff_neg | -0.99999 | -1.001 | -0.999 | V | PASS |

## Diff report

All target metrics are within spec.
