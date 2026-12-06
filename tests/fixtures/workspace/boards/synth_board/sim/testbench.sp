* Synthetic Stage 4 testbench (README.md section 3, Stage 4).
V1 in 0 DC 1 AC 1
R1 in out 1k
R2 out 0 1k
C1 out 0 1u
.control
dc V1 0 2 0.5
meas dc vout_dc find v(out) at=1
ac dec 10 1 1k
meas ac gain_at_100 find vm(out) at=100
tran 1u 2m
meas tran vout_max max v(out) from=1m to=2m
.endc
.end
