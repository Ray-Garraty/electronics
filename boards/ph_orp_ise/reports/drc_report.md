# DRC report

- gate: G5
- board: ph_orp_ise
- board_sha256: f40525abf766fa18a086901670829d7eaccf714b29ad139483dca7f12a549b79
- netlist_sha256: a5dbd896027eac90e5a464a8778ef64b7150e277c603d03839d7d689581f6414
- constraints_sha256: eee037c02067485d8bc20b3e7865f6bf65d09149202f2cca35bc0e925645a670
- drc_errors: 0
- drc_warnings: 64

## Effective minima

| scope | clearance_mm | track_width_mm | annular_ring_mm |
|---|---|---|---|
| board | 0.153207 | 0.3 | 0.4 |
| netclass Default | 0.153207 | 0.3 | 0.4 |
| custom rules | 0.153207 | 0.2 | 0.4 |

## DRC justifications

- lib_footprint_issues: advisory library-vs-embedded footprint metadata check; the embedded footprints in design/ are the committed manufacturing truth.
- silk_edge_clearance: the milled prototype exports no silkscreen, so this warning is not manufactured.
- silk_over_copper: the milled prototype exports no silkscreen, so this warning is not manufactured.
- silk_overlap: the milled prototype exports no silkscreen, so this warning is not manufactured.

## Routing quality (advisory)

Not a commit gate; hard gates (DRC, G-Parity, invariants) are unchanged.

- copper_length_mm: 347.929
- vias: 15
- bends: 104
- same_net_cycles: 0
- immediate_reversals: 0
- detour_ratio: 1.001 (flag above 1.5)

detour_ratio compares routed copper to the rectilinear MST lower bound over
each net's pad and via points.

| net | length_mm | vias | bends | cycles | reversals | lower_bound_mm | detour_ratio |
|---|---|---|---|---|---|---|---|
| +3V3 | 41.335 | 0 | 15 | 0 | 0 | 40.510 | 1.020 |
| +5V | 65.767 | 3 | 15 | 0 | 0 | 59.488 | 1.106 |
| AIN0 | 12.766 | 0 | 4 | 0 | 0 | 15.350 | 0.832 |
| AIN1 | 23.920 | 2 | 8 | 0 | 0 | 21.950 | 1.090 |
| GND | 69.024 | 5 | 23 | 0 | 0 | 74.655 | 0.925 |
| SCL | 31.883 | 2 | 8 | 0 | 0 | 25.505 | 1.250 |
| SDA | 19.489 | 2 | 5 | 0 | 0 | 24.540 | 0.794 |
| VG | 44.599 | 1 | 10 | 0 | 0 | 45.234 | 0.986 |
| VG_REF | 15.615 | 0 | 6 | 0 | 0 | 15.155 | 1.030 |
| VIN_BUF | 5.851 | 0 | 2 | 0 | 0 | 6.815 | 0.859 |
| VIN_ELEC | 4.377 | 0 | 2 | 0 | 0 | 4.670 | 0.937 |
| VOUT_A | 9.906 | 0 | 3 | 0 | 0 | 9.815 | 1.009 |
| VREF_2V5 | 3.396 | 0 | 3 | 0 | 0 | 3.950 | 0.860 |
| unconnected-(U3-ALERT{slash}RDY-Pad2) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
