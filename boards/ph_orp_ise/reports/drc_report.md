# DRC report

- gate: G5
- board: ph_orp_ise
- board_sha256: 0ba8f0ad1577976109a3cf1306953622b5f9569f6817f09b2ef06dfd17a456a4
- netlist_sha256: 63587c0da2b9a2754ae578a964e8fc3c71d179306dd9900b9c65b094d907ddf0
- constraints_sha256: eaa2aea21714e02086d4d98023248944a5d0749129a4cb3b9da342ee36b8e75c
- drc_errors: 0
- drc_warnings: 61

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
