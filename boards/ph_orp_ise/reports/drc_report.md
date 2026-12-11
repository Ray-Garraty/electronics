# DRC report

- gate: G5
- board: ph_orp_ise
- board_sha256: ba3968e7a89862e84dea44f1255316630b1c361605c471e264e859c3abc9be4a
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
