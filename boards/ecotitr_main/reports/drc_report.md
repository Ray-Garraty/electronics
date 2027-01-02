# DRC report

- gate: G5
- board: ecotitr_main
- board_sha256: 82237f7fccffa9cb5d2aebc5ddcbaf8181b310c5d0c58626a5b742b695ffa31b
- netlist_sha256: f6cf91c2e0c604462f39feb4f799bb535d98f159fd2e2bddad980778e849c8f2
- constraints_sha256: bc14729fca2c40e7218b64013f302c3704fe2afe94605c786cd169090ee0087e
- drc_errors: 0
- drc_warnings: 102

## Effective minima

| scope | clearance_mm | track_width_mm | annular_ring_mm |
|---|---|---|---|
| board | 0.153207 | 0.5 | 0.4 |
| netclass Default | 0.153207 | 0.5 | 0.4 |
| custom rules | 0.153207 | 0.5 | 0.4 |

## DRC justifications

- lib_footprint_issues: Advisory library-vs-embedded footprint metadata check; the embedded footprints in design/ are the committed manufacturing truth.
- silk_edge_clearance: The milled prototype exports no silkscreen, so this warning is not manufactured.
- silk_over_copper: The milled prototype exports no silkscreen, so this warning is not manufactured.
- silk_overlap: The milled prototype exports no silkscreen, so this warning is not manufactured.

## Routing quality (advisory)

Not a commit gate; hard gates (DRC, G-Parity, invariants) are unchanged.

- copper_length_mm: 2277.417
- vias: 38
- bends: 267
- same_net_cycles: 0
- immediate_reversals: 0
- detour_ratio: 0.979 (flag above 1.5)

detour_ratio compares routed copper to the rectilinear MST lower bound over
each net's pad and via points.

| net | length_mm | vias | bends | cycles | reversals | lower_bound_mm | detour_ratio |
|---|---|---|---|---|---|---|---|
| +24V | 154.238 | 1 | 12 | 0 | 0 | 170.004 | 0.907 |
| +24V_FUSED | 8.479 | 2 | 1 | 0 | 0 | 11.426 | 0.742 |
| +24V_IN | 22.798 | 0 | 1 | 0 | 0 | 28.363 | 0.804 |
| +24V_VALVE | 20.516 | 0 | 3 | 0 | 0 | 23.137 | 0.887 |
| +3V3 | 315.006 | 6 | 29 | 0 | 0 | 318.393 | 0.989 |
| +3V3_RAW | 17.053 | 0 | 1 | 0 | 0 | 24.920 | 0.684 |
| +5V | 97.735 | 2 | 11 | 0 | 0 | 93.741 | 1.043 |
| +5V_RAW | 17.570 | 0 | 1 | 0 | 0 | 17.782 | 0.988 |
| +5V_STIR | 21.185 | 1 | 2 | 0 | 0 | 24.469 | 0.866 |
| BOOT0 | 13.707 | 0 | 2 | 0 | 0 | 13.775 | 0.995 |
| CROWBAR_GATE | 18.163 | 0 | 4 | 0 | 0 | 20.013 | 0.908 |
| DS18B20_CONN | 23.972 | 1 | 2 | 0 | 0 | 28.175 | 0.851 |
| DS18B20_DATA | 54.961 | 2 | 5 | 0 | 0 | 44.899 | 1.224 |
| ESP_EN | 42.257 | 3 | 5 | 0 | 0 | 43.221 | 0.978 |
| GND | 438.521 | 2 | 55 | 0 | 0 | 485.052 | 0.904 |
| I2C_SCL | 90.142 | 1 | 10 | 0 | 0 | 77.720 | 1.160 |
| I2C_SDA | 65.415 | 1 | 5 | 0 | 0 | 73.950 | 0.885 |
| LED_A | 38.314 | 1 | 7 | 0 | 0 | 41.325 | 0.927 |
| LIMIT_EMPTY | 54.651 | 2 | 6 | 0 | 0 | 60.462 | 0.904 |
| LIMIT_EMPTY_CONN | 27.730 | 0 | 5 | 0 | 0 | 33.175 | 0.836 |
| LIMIT_FULL | 74.387 | 2 | 13 | 0 | 0 | 77.536 | 0.959 |
| LIMIT_FULL_CONN | 5.382 | 0 | 1 | 0 | 0 | 5.675 | 0.948 |
| MOTOR_1A | 18.264 | 0 | 3 | 0 | 0 | 18.680 | 0.978 |
| MOTOR_1B | 15.545 | 0 | 1 | 0 | 0 | 18.720 | 0.830 |
| MOTOR_2A | 11.953 | 0 | 3 | 0 | 0 | 11.140 | 1.073 |
| MOTOR_2B | 9.211 | 0 | 2 | 0 | 0 | 10.500 | 0.877 |
| STEP_DIR | 31.418 | 1 | 4 | 0 | 0 | 35.190 | 0.893 |
| STEP_EN | 38.860 | 1 | 4 | 0 | 0 | 41.360 | 0.940 |
| STEP_STEP | 30.891 | 1 | 4 | 0 | 0 | 33.920 | 0.911 |
| STIR_CTRL | 43.031 | 0 | 4 | 0 | 0 | 50.515 | 0.852 |
| STIR_GATE | 14.232 | 0 | 2 | 0 | 0 | 15.637 | 0.910 |
| STIR_LOW | 15.476 | 0 | 2 | 0 | 0 | 17.562 | 0.881 |
| U0RXD | 79.454 | 1 | 3 | 0 | 0 | 72.869 | 1.090 |
| U0TXD | 76.374 | 1 | 5 | 0 | 0 | 60.636 | 1.260 |
| U2RXD | 60.078 | 2 | 11 | 0 | 0 | 39.789 | 1.510 |
| U2TXD | 20.196 | 0 | 1 | 0 | 0 | 25.175 | 0.802 |
| U2TXD_MCU | 81.622 | 2 | 15 | 0 | 0 | 47.964 | 1.702 |
| UART2_RPI | 21.231 | 0 | 1 | 0 | 0 | 27.675 | 0.767 |
| VALVE_CTRL | 38.091 | 0 | 8 | 0 | 0 | 38.195 | 0.997 |
| VALVE_GATE | 28.812 | 2 | 8 | 0 | 0 | 21.553 | 1.337 |
| VALVE_LOW | 20.494 | 0 | 5 | 0 | 0 | 21.938 | 0.934 |
| unconnected-(D4-NC-Pad2) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
| unconnected-(U1-CLK-Pad20) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
| unconnected-(U1-CMD-Pad19) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
| unconnected-(U1-GPIO12-Pad14) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
| unconnected-(U1-GPIO13-Pad16) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
| unconnected-(U1-GPIO15-Pad23) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
| unconnected-(U1-GPIO2-Pad24) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
| unconnected-(U1-GPIO21-Pad33) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
| unconnected-(U1-GPIO22-Pad36) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
| unconnected-(U1-GPIO34-Pad6) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
| unconnected-(U1-GPIO36-Pad4) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
| unconnected-(U1-GPIO39-Pad5) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
| unconnected-(U1-GPIO4-Pad26) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
| unconnected-(U1-GPIO5-Pad29) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
| unconnected-(U1-NC-Pad32) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
| unconnected-(U1-SD0-Pad21) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
| unconnected-(U1-SD1-Pad22) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
| unconnected-(U1-SD2-Pad17) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
| unconnected-(U1-SD3-Pad18) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
| unconnected-(U2-CLK-Pad6) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
| unconnected-(U2-MS1-Pad2) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
| unconnected-(U2-MS2-Pad3) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
| unconnected-(U2-RX-Pad4) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
| unconnected-(U2-TX-Pad5) | 0.000 | 0 | 0 | 0 | 0 | 0.000 | 1.000 |
