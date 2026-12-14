# DRC report

- gate: G5
- board: ph_orp_ise
- board_sha256: dce3473021c5db3f2be222915df1e57bfc6cc77ac307d1c6be23acb421ff26c4
- netlist_sha256: a5dbd896027eac90e5a464a8778ef64b7150e277c603d03839d7d689581f6414
- constraints_sha256: eee037c02067485d8bc20b3e7865f6bf65d09149202f2cca35bc0e925645a670
- drc_errors: 0
- drc_warnings: 64

## Effective minima

| scope | clearance_mm | track_width_mm | annular_ring_mm |
|---|---|---|---|
| board | 0.25 | 0.2 | 0.4 |
| netclass Default | 0.25 | 0.2 | 0.4 |
| custom rules | 0.153207 | 0.2 | 0.4 |

## DRC justifications

- lib_footprint_issues: advisory library-vs-embedded footprint metadata check; the embedded footprints in design/ are the committed manufacturing truth.
- silk_edge_clearance: the milled prototype exports no silkscreen, so this warning is not manufactured.
- silk_over_copper: the milled prototype exports no silkscreen, so this warning is not manufactured.
- silk_overlap: the milled prototype exports no silkscreen, so this warning is not manufactured.

## Routing quality (advisory)

Not a commit gate; hard gates (DRC, G-Parity, invariants) are unchanged.

- copper_length_mm: 344.620
- vias: 7
- bends: 112
- same_net_cycles: 0
- immediate_reversals: 0
- detour_ratio: 0.964 (flag above 1.5)

detour_ratio compares routed copper to the rectilinear MST lower bound over
each net's pad and via points.

| net | length_mm | vias | bends | cycles | reversals | lower_bound_mm | detour_ratio |
|---|---|---|---|---|---|---|---|
| +3V3 | 38.856 | 0 | 11 | 0 | 0 | 40.510 | 0.959 |
| +5V | 52.701 | 2 | 17 | 0 | 0 | 59.799 | 0.881 |
| AIN0 | 13.821 | 0 | 7 | 0 | 0 | 15.350 | 0.900 |
| AIN1 | 16.141 | 0 | 2 | 0 | 0 | 21.950 | 0.735 |
| GND | 81.267 | 0 | 33 | 0 | 0 | 70.600 | 1.151 |
| SCL | 23.526 | 2 | 5 | 0 | 0 | 25.598 | 0.919 |
| SDA | 20.325 | 1 | 5 | 0 | 0 | 24.540 | 0.828 |
| VG | 46.046 | 0 | 12 | 0 | 0 | 48.985 | 0.940 |
| VG_REF | 16.298 | 0 | 7 | 0 | 0 | 15.155 | 1.075 |
| VIN_BUF | 12.778 | 2 | 6 | 0 | 0 | 11.500 | 1.111 |
| VIN_ELEC | 9.457 | 0 | 1 | 0 | 0 | 9.750 | 0.970 |
| VOUT_A | 9.980 | 0 | 3 | 0 | 0 | 9.815 | 1.017 |
| VREF_2V5 | 3.424 | 0 | 3 | 0 | 0 | 3.950 | 0.867 |
| unconnected-(U3-ALERT{slash}RDY-Pad2) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
