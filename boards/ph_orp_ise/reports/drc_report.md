# DRC report

- gate: G5
- board: ph_orp_ise
- board_sha256: 45dc03e688eebf18dea747f326143d5270cef0a7cd39408d171243ca5add3220
- netlist_sha256: a2884ab20e412ee2801cc08da5ea6dd31386d98f2f1fef13bbc135a1e0c4b403
- constraints_sha256: 06a74ccf57cf37fddcc63ad18bf261e6cce445266892cec7d930815cd0ed540c
- drc_errors: 0
- drc_warnings: 67

## Effective minima

| scope | clearance_mm | track_width_mm | annular_ring_mm |
|---|---|---|---|
| board | 0.153207 | 0.3 | 0.4 |
| netclass Default | 0.153207 | 0.3 | 0.4 |
| custom rules | 0.153207 | 0.3 | 0.4 |

## DRC justifications

- lib_footprint_issues: Advisory library-vs-embedded footprint metadata check; the embedded footprints in design/ are the committed manufacturing truth.
- silk_edge_clearance: The milled prototype exports no silkscreen, so this warning is not manufactured.
- silk_over_copper: The milled prototype exports no silkscreen, so this warning is not manufactured.
- silk_overlap: The milled prototype exports no silkscreen, so this warning is not manufactured.

## Routing quality (advisory)

Not a commit gate; hard gates (DRC, G-Parity, invariants) are unchanged.

- copper_length_mm: 345.663
- vias: 14
- bends: 104
- same_net_cycles: 0
- immediate_reversals: 0
- detour_ratio: 0.959 (flag above 1.5)

detour_ratio compares routed copper to the rectilinear MST lower bound over
each net's pad and via points.

| net | length_mm | vias | bends | cycles | reversals | lower_bound_mm | detour_ratio |
|---|---|---|---|---|---|---|---|
| +3V3 | 43.772 | 1 | 15 | 0 | 0 | 40.510 | 1.081 |
| +5V | 65.767 | 3 | 15 | 0 | 0 | 59.488 | 1.106 |
| AIN0 | 15.473 | 0 | 6 | 0 | 0 | 19.850 | 0.780 |
| AIN1 | 22.224 | 2 | 6 | 0 | 0 | 28.449 | 0.781 |
| GND | 69.567 | 3 | 22 | 0 | 0 | 77.017 | 0.903 |
| SCL | 25.142 | 2 | 9 | 0 | 0 | 23.725 | 1.060 |
| SDA | 20.399 | 2 | 6 | 0 | 0 | 25.809 | 0.790 |
| VG | 44.147 | 1 | 9 | 0 | 0 | 45.234 | 0.976 |
| VG_REF | 15.642 | 0 | 6 | 0 | 0 | 15.155 | 1.032 |
| VIN_BUF | 5.851 | 0 | 2 | 0 | 0 | 6.815 | 0.859 |
| VIN_ELEC | 4.377 | 0 | 2 | 0 | 0 | 4.670 | 0.937 |
| VOUT_A | 9.906 | 0 | 3 | 0 | 0 | 9.815 | 1.009 |
| VREF_2V5 | 3.396 | 0 | 3 | 0 | 0 | 3.950 | 0.860 |
| unconnected-(U3-ALERT{slash}RDY-Pad2) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
