# Sourcing notes

Stage 2 selection for ph_orp_ise.

- Operator confirmed that the selected parts are on hand. For those rows the
  BOM records `vendor=on-hand`, `sku=on-hand`, `price_rub=0`, `stock=1`.
  The zero price means "already purchased / not tracked", not a market quote.
- Resistors come from the operator's on-hand 0603 assortment (0 ohm to
  10 Mohm, all +/-1 %). R3-R7 use the 1 % parts directly. R1/R2 (VG divider)
  must hold a 0.1 % ratio, so a measured pair is selected from the kit
  rather than buying 0.1 % parts: measure R1 and R2, pick a pair whose
  R2/(R1+R2) ratio is within 0.1 % of 0.5, and record the measured values in
  the assembly notes. This keeps VG inside the TS 1.240-1.260 V window.
  The 0.1 % thin-film part is recorded as a purchase alternative only.
  The operator confirmed the kit holds >=5 pieces of 10 kOhm, enough to pair.
- The ADS1115 is sourced from ChipDip: SKU 9000555897, 200 RUB per unit,
  in stock in Moscow. `stock=1` is the conservative lower bound the gate
  requires; the exact warehouse quantity is not machine-readable.
- The ADC clamp uses four on-hand single BAT54 Schottky diodes (UMW,
  SOT-23-3, ChipDip SKU 9001106102), two per channel. BAT54 has higher
  reverse leakage than BAV199 (2 uA max at 25 V, 25 C; roughly 10-100 nA at
  the 1-3 V operating point), but the clamp sits after R5/R6 = 1 kOhm on the
  low-impedance side, so the leakage error stays well below the 1 mV
  accuracy target. BAT54's lower Vf also clamps closer to the ADC abs-max.
  The operator chose to keep the on-hand BAT54 rather than buy BAV199.
- Decoupling capacitors C1-C6 are the operator's on-hand 0805 Y5V assortment
  (E12 0.01-1 uF). Y5V has a strong temperature coefficient (+22/-82 % over
  -30..+85 C) and DC-bias derating, so effective capacitance at 5 V/3.3 V is
  lower than nominal. They are used only for supply decoupling. The operator
  confirmed the on-hand parts are rated >= 10 V.
- C7 is a 100 nF X7R 0805 (`cc0805krx7r9bb104`, on hand, stock 1) across
  AIN0-AIN1 near U3 for the differential input filter, not supply decoupling.
  The X7R dielectric keeps its value over temperature and bias.
- The alternative candidate in every block was not purchased. It is recorded
  with `vendor=not-purchased`, `sku=n/a`, `price_rub=0`, `stock=0` so G2 can
  check that at least two catalog variants exist per block.
- Other RU vendor pages (chipdip.ru search, ozon.ru, electronshik.ru) either
  returned 403, required JavaScript/captcha, or reported the part as not
  supplied, so live market prices and stock could not be captured without
  inventing data.
- Datasheet provenance: each selected variant keeps a committed text record
  (`datasheets/datasheet.txt`) with source, URL, PDF hash and key parameters.
  For J2/HYR-0142AR the operator asked to also commit the vendor PDF
  (`lib/components/hoyutec_hyr_0142ar/datasheets/HYR-0142AR.pdf`, DOC061768213);
  the earlier "PDFs are not committed" convention now applies only to the parts
  whose PDFs were verified from /tmp (REQ-019).
- J2 is the ChipDip HOYUTEC HYR-0142AR (21560, 240 RUB/unit, in stock Moscow,
  `stock=1` as the conservative lower bound): 2 x 0.7 mm electrical holes at
  2.54 mm and 2 x 1.8 mm mounting posts at 10.16 mm, rows 5.08 mm apart. The
  amphenol_112116 stays as an on-hand alternative with a different hole pattern.
  The 1.8 mm drill was added to the CNC3020 inventory (MA-001).
- The selected connector variants use custom millable footprints so the
  through-hole annular ring meets the CNC3020 0.4 mm limit; the exact mechanical
  fit is verified at Stage 5.
- J3 is not a board BOM item: the 4 mm banana jack is panel-mounted on the
  enclosure and wired to the board. The board carries only a round solder pad
  (hole Ø1.0 mm, pad Ø2.2 mm, annular ring 0.6 mm as on J1) on VG and is listed
  in `board.yaml` `local_parts` instead of `selected.csv`.
