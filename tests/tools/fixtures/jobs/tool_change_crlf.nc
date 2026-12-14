G21 G90
( preamble comment )

G0 X0 Y0 Z5
(MSG, Change tool bit to mill diameter 0.4mm)
M0
G1 Z-0.5 F100
G1 X10 Y0 F200
G4 P0.5 (MSG, settle)
(MSG, job done)
M2
