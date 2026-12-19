# Sourcing notes

Stage 2 selection for the `ecotitr_main` power-regulator blocks.

- The operator confirmed a 24 V / 1.5 A external PSU with output tolerance
  +/-10 % (maximum 26.4 V). That leaves 1.6 V margin to the R-78E 28 V input
  maximum; check PSU start-up/transient overshoot on the bench or add an input
  clamp if needed. The datasheet also recommends a soft-start supply at power-up.
- The operator selected the RECOM R-78E-1.0 switching-regulator modules for both
  secondary rails instead of the LM2596S buck ICs and their external networks.
  The operator provided ChipDip product URLs and confirmed both modules are
  orderable in Russia:
  - `R-78E3.3-1.0`: ChipDip SKU 9000381832 (7-28 V input, 3.3 V / 1.0 A).
  - `R-78E5.0-1.0`: ChipDip SKU 9000381834 (8-28 V input, 5.0 V / 1.0 A).
  ChipDip product pages returned 403 (DDoS-Guard) in this session, so price and
  warehouse quantity could not be read. `price_rub=0` means "not quoted", not a
  free part; `stock=1` is the conservative gate lower bound, not a warehouse
  count. Confirm price/quanity at order time.
- Datasheet provenance: RECOM `R-78E-1.0` datasheet REV. 3/2016,
  `https://static.chipdip.ru/lib/468/DOC002468954.pdf`
  (SHA-256 `321ebe97cb0e33ac3d724c1d17b637b611638dce44f095edd7ae3927c6c9b0d5`),
  committed as `datasheets/DOC002468954.pdf` for both selected variants with
  extracted parameters in `datasheets/datasheet.txt` and `params.yaml`.
  The newer RECOM revision 9/2024 was also checked: it documents continuous
  short-circuit protection with automatic recovery and gives efficiency
  91 %/84 % (3.3 V) and 93 %/85 % (5.0 V) at min/max Vin, but omits the explicit
  OCP 200 % table line present in REV. 3/2016.
- Selection rationale against TS 3.2/3.3: both modules are rated 1.0 A, above
  the 0.2 A stirrer plus AFE load on 5 V and the 0.5 A minimum/0.379 A RF peak
  on 3.3 V. REV. 3/2016 documents Short Circuit Protection with automatic
  recovery and Over Current Protection at 200 % load (2 A). The modules remove
  L1/L2, D6/D7 and the feedback networks; series fuses F2/F3, output bulk
  capacitors C13/C11 and the 3.3 V crowbar D4/Q3 remain in place.
- Capacitive load: the R-78E datasheet limits maximum capacitive load to
  220 uF. The retained output capacitors C13/C11 are 100 uF 16 V in the
  `local:CP_Radial_D6.3_P2.5` through-hole radial footprint (6.3 mm body,
  2.5 mm lead pitch, wire leads through the board; previously impossible
  100 uF in `local:C_0805`);
  total rail capacitance including the existing local decoupling is about
  110 uF on +5V and 122 uF on +3V3, below 220 uF. Output ripple is specified
  at 120 mVp-p typ (20 MHz BW) with 100 nF MLCC; verify 3.3 V ESP32 RF and 5 V
  analog noise on the bench and check the crowbar trip margin against the
  +/-5 % maximum output accuracy.
- Alternative candidates `lm2596s_3_3` and `lm2596s_5_0` are not purchased
  (`vendor=not-purchased`, `sku=n/a`, `price_rub=0`, `stock=0`) and are kept as
  the rejected alternatives for G2 comparison. Their text provenance cites TI
  LM2596 SNVS124; the PDF is not committed for an unselected alternative.
- EMC filter: the R-78E datasheet lists an optional external EN55022/EN55032
  filter (10 uF MLCC input/output plus 10-33 uH choke in REV. 3/2016; model-
  specific values in REV. 9/2024). Not fitted by default; add if emission
  compliance or bench noise requires it.
