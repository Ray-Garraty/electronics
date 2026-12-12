# DRC report

- gate: G5
- board: ph_orp_ise
- board_sha256: 860c23b420970fa58115251b1f56fddede178574e7a115b205c8305190216c93
- netlist_sha256: a5dbd896027eac90e5a464a8778ef64b7150e277c603d03839d7d689581f6414
- constraints_sha256: 8e3ecb580174837bc2142c23d907eb68c3eab837f32224705eb9a07aa262212f
- drc_errors: 0
- drc_warnings: 64

## Effective minima

| scope | clearance_mm | track_width_mm | annular_ring_mm |
|---|---|---|---|
| board | 0.15 | 0.2 | 0.4 |
| netclass Default | 0.15 | 0.2 | 0.4 |
| custom rules | 0.142318 | 0.2 | 0.4 |

## DRC justifications

- lib_footprint_issues: advisory library-vs-embedded footprint metadata check; the embedded footprints in design/ are the committed manufacturing truth.
- silk_edge_clearance: the milled prototype exports no silkscreen, so this warning is not manufactured.
- silk_over_copper: the milled prototype exports no silkscreen, so this warning is not manufactured.
- silk_overlap: the milled prototype exports no silkscreen, so this warning is not manufactured.

## Routing quality (advisory)

Not a commit gate; hard gates (DRC, G-Parity, invariants) are unchanged.

- copper_length_mm: 297.398
- vias: 2
- bends: 125
- same_net_cycles: 0
- immediate_reversals: 0
- detour_ratio: 0.947 (flag above 1.5)

detour_ratio compares routed copper to the rectilinear MST lower bound over
each net's pad and via points.

| net | length_mm | vias | bends | cycles | reversals | lower_bound_mm | detour_ratio |
|---|---|---|---|---|---|---|---|
| +3V3 | 29.365 | 0 | 21 | 0 | 0 | 30.570 | 0.961 |
| +5V | 56.311 | 0 | 21 | 0 | 0 | 55.025 | 1.023 |
| AIN0 | 13.120 | 0 | 3 | 0 | 0 | 17.850 | 0.735 |
| AIN1 | 18.038 | 0 | 4 | 0 | 0 | 24.250 | 0.744 |
| GND | 70.847 | 1 | 37 | 0 | 0 | 68.300 | 1.037 |
| SCL | 8.594 | 0 | 4 | 0 | 0 | 9.220 | 0.932 |
| SDA | 11.859 | 0 | 7 | 0 | 0 | 12.090 | 0.981 |
| VG | 48.006 | 1 | 9 | 0 | 0 | 52.598 | 0.913 |
| VG_REF | 13.707 | 0 | 10 | 0 | 0 | 15.155 | 0.904 |
| VIN_BUF | 5.820 | 0 | 2 | 0 | 0 | 6.815 | 0.854 |
| VIN_ELEC | 9.457 | 0 | 2 | 0 | 0 | 9.750 | 0.970 |
| VOUT_A | 8.908 | 0 | 2 | 0 | 0 | 8.315 | 1.071 |
| VREF_2V5 | 3.365 | 0 | 3 | 0 | 0 | 3.950 | 0.852 |
| unconnected-(U3-ALERT{slash}RDY-Pad2) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
