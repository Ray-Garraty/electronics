# G4 simulation verdict

- board: ph_orp_ise
- gate: G4
- verdict: PASS
- testbench: sim/testbench.sp
- schematic_sha256: 11eab17f85262cb86079062d009dfc58d2c0a0ded00185208b24e4bc861162ad
- netlist_sha256: 63587c0da2b9a2754ae578a964e8fc3c71d179306dd9900b9c65b094d907ddf0
- testbench_sha256: ee15220f9f2dd44358877397e54dd6d2b12a74e24732a9872fe1f671b620b0bb

| id | statement | analysis | measure | measured | min | max | unit | result |
|---|---|---|---|---|---|---|---|---|
| SIM-001 | Quiescent AIN0 sits at VG within the reference/divider/offset budget | dc | vain0_zero | 1.250008 | 1.24 | 1.26 | V | PASS |
| SIM-002 | Differential output is zero at Vin=0 within the two-buffer offset budget | dc | vdiff_zero | 8.752021e-06 | -0.001 | 0.001 | V | PASS |
| SIM-003 | Input-referred analog noise (0.1-10 Hz, ADC excluded) stays within budget | noise | inoise_rms | 4.0631e-07 | - | 5e-06 | V | PASS |
| SIM-004 | At +1 V input, AIN0 stays in the 0.25-2.25 V window | dc | vain0_pos | 2.250007 | 2.24 | 2.26 | V | PASS |
| SIM-005 | At -1 V input, AIN0 stays in the 0.25-2.25 V window | dc | vain0_neg | 0.2500085 | 0.24 | 0.26 | V | PASS |
| SIM-006 | Differential gain is unity at +1 V input | dc | vdiff_pos | 1.000008 | 0.999 | 1.001 | V | PASS |
| SIM-007 | Differential gain is unity at -1 V input | dc | vdiff_neg | -0.9999902 | -1.001 | -0.999 | V | PASS |

## Diff report

All target metrics are within spec.
