* ph_orp_ise Stage 4 testbench (README.md section 3, Stage 4).
* VIN is the electrode potential between the BNC centre (VIN_ELEC) and the
* reference node VG, so AIN0 = VG + VIN and AIN1 = VG.
.include sim/models/model.lib

V5 +5V 0 DC 5
V3 +3V3 0 DC 3.3
VIN VIN_ELEC VG DC 0 AC 1

XU2 +5V VREF_2V5 0 REF3025
R1 VREF_2V5 VG_REF 10k
R2 VG_REF 0 10k
XU1B VG_REF VG VG TLC4502_OP

R4 VIN_ELEC VIN_BUF 1MEG
XU1A VIN_BUF VOUT_A VOUT_A TLC4502_OP
R5 VOUT_A AIN0 1k
R6 VG AIN1 1k
D2 AIN0 +3V3 BAT54
C7 AIN0 AIN1 100n
Bdiff vdiff 0 V = V(AIN0)-V(AIN1)

.control
dc VIN -1 1 0.5
meas dc vain0_zero find v(AIN0) at=0
meas dc vdiff_zero find v(vdiff) at=0
meas dc vain0_pos find v(AIN0) at=1
meas dc vain0_neg find v(AIN0) at=-1
meas dc vdiff_pos find v(vdiff) at=1
meas dc vdiff_neg find v(vdiff) at=-1
noise v(AIN0) VIN dec 10 0.1 10
echo "inoise_rms = $&inoise_total"
.endc
.end
