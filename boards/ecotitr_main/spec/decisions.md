# Decision log

Each approval records the date, actor, rationale and the hash of the approved
artifact. Human gates remain human decisions.

## Requirement decisions (Stage 0, pre-G0)

Requirement decisions from the TS discussion. They are not gate approvals; G0 is
deterministic and G1/G2/G3/G5 remain human gates. The TS itself is a draft for
operator approval.

```yaml
decisions:
  - id: REQ-001
    date: 2026-12-16
    actor: operator+agent
    topic: board_id
    decision: "ecotitr_main"
    rationale: "Operator chose the board id ecotitr_main for the EcoTiter controller board."
  - id: REQ-002
    date: 2026-12-16
    actor: operator+agent
    topic: analog_frontend
    decision: "pH/ORP analog front-end is the separate existing board boards/ph_orp_ise/; the controller board carries no BNC, no PH4502C, no ADS1115 and no analog buffer. The controller connects to ph_orp_ise through its 5-pin interface (5V, 3.3V, GND, SDA, SCL) and supplies 5V and 3.3V."
    rationale: "Operator: «Отдельная физически изолированная схема и плата boards/ph_orp_ise/». Reuse the existing approved AFE instead of duplicating it (AGENTS.md DRY)."
  - id: REQ-003
    date: 2026-12-16
    actor: operator+agent
    topic: mcu
    decision: "ESP32-WROOM-32E module (classic ESP32-D0WD-V3, PSRAM=0, 4 MB flash variant), soldered on the board."
    rationale: "Operator selected the soldered WROOM-32E module; no PSRAM keeps GPIO16/17 free for UART2 (firmware hardware.md §2.1)."
  - id: REQ-004
    date: 2026-12-16
    actor: operator+agent
    topic: stepper_driver
    decision: "TMC2209 stepstick module in a 2x8, 2.54 mm socket (VREF pot on the module); STEP/DIR/EN on GPIO25/26/27; VMOT = 24 V; external 10 kOhm pull-up on EN to 3V3."
    rationale: "Operator selected the stepstick socket. Step/dir only, no UART (firmware hardware.md §3.1). EN pull-up keeps the driver disabled through reset."
  - id: REQ-005
    date: 2026-12-16
    actor: operator+agent
    topic: usb_serial
    decision: "No USB connector and no USB-UART bridge on the board. UART0 console (GPIO1 TX, GPIO3 RX, GND) is exposed on a JST-XH 2.54 connector for an external 3.3 V USB-UART adapter, 115200 8N1."
    rationale: "Operator: «Без USB на плате: внешний USB-UART адаптер»."
  - id: REQ-006
    date: 2026-12-16
    actor: operator+agent
    topic: connector_family
    decision: "All field connectors are JST-XH 2.54 (XH series) including 24 V input, motor, valve, stirrer, limit switches, DS18B20, UART2, UART0 adapter and ph_orp_ise interface."
    rationale: "Operator: «Все полевые — JST-XH 2.54». Keyed and compact; contact current rating is checked against operator currents at Stage 2."
  - id: REQ-007
    date: 2026-12-16
    actor: operator+agent
    topic: valve_driver
    decision: "Solenoid valve coil 24 V, 0.1 A (operator-confirmed, overriding firmware hardware.md §5 which says 5 V). On-board low-side MOSFET + flyback diode from the 24 V rail; GPIO14 LOW = input (off), HIGH = output (energised); gate pull-down 10 kOhm to GND so the valve is off in reset/high-Z."
    rationale: "Operator: «Драйвер на плате: MOSFET + flyback» and «Клапан 24 В, 0,1 А — драйвер от шины 24 В». Conflict with hardware.md §5 resolved by the operator in favour of 24 V."
  - id: REQ-008
    date: 2026-12-16
    actor: operator+agent
    topic: stirrer_driver
    decision: "Stirrer is a 5 V DC load, 0.2 A. On-board low-side MOSFET + flyback diode from the 5 V rail; GPIO23 active HIGH, external 10 kOhm pull-down to GND."
    rationale: "Operator: «DC-мешалка от 5 В, MOSFET на плате» and «мешалка: 5В, 0.2А»."
  - id: REQ-009
    date: 2026-12-16
    actor: operator+agent
    topic: power_input
    decision: "Single 24 V DC input from an external PSU rated 24 V / 1.5 A, with a series fuse and reverse-polarity protection (P-MOSFET or diode) on the board."
    rationale: "Operator: «Один вход 24 В, buck 24→5 В и 3,3 В на плате», «Предохранитель + защита от переполюсовки», «БП 24В, 1,5А»."
  - id: REQ-010
    date: 2026-12-16
    actor: operator+agent
    topic: power_tree
    decision: "On-board step-down (buck) converters derive 5 V and 3.3 V from the 24 V input. 24 V feeds TMC2209 VMOT, the valve coil and the buck inputs; 5 V feeds the stirrer and ph_orp_ise analog 5 V; 3.3 V feeds the ESP32-WROOM-32E, logic pull-ups, DS18B20, LED and ph_orp_ise digital 3.3 V."
    rationale: "Operator selected one 24 V input with on-board buck 24->5 V and 3.3 V; operator load values: motor ~1 A @24 V, valve 0.1 A @24 V, stirrer 0.2 A @5 V."
  - id: REQ-011
    date: 2026-12-16
    actor: operator+agent
    topic: rail_fault_protection
    decision: "The 24 V -> 3.3 V converter MUST be short-circuit and overload resistant with built-in current limiting/hiccup output shutoff and a series fuse. On a regulator input-to-output short (24 V pass-through), a shunt overvoltage clamp (TVS/Zener/SCR crowbar) must keep the 3.3 V side below the ESP32 absolute maximum (3.6 V per ESP32 datasheet) or open the fuse before the ESP32 is damaged. Each secondary rail (5 V, 3.3 V) and each driver output is independently protected; any exposed field connection may be shorted during live experimental modification without damaging the ESP32 or board."
    rationale: "Operator: «По преобразователю питания 24В -> 3.3В: хотелось бы, чтобы он был устойчив коротким замыканиям и перегрузкам, чтобы при нештатной ситуации уходил в защиту и отключал выходное напряжение, или на крайнем случае, перегорал бы предохранитель. Иначе сожжём ESP32»; «У меня уже была ситуация, когда я использовал LM317, который при перегрузке сгорел и прокинул на ESP32 входное напряжение 24В...»; «У нас экспериментальный прибор, в который могут вноситься изменения прямо на лету, что легко может привести к перегрузками и коротким замыканиям вторичных цепей»."
  - id: REQ-012
    date: 2026-12-16
    actor: operator+agent
    topic: envelope
    decision: "Board envelope 100 x 70 mm; four Ø3 mm corner mounting/registration holes."
    rationale: "Operator selected 100x70 mm with 4x Ø3 mm holes."
  - id: REQ-013
    date: 2026-12-16
    actor: operator+agent
    topic: process_material
    decision: "Two-sided milled FR-4, 1.5 mm, 18 um copper per side, back copper = signal layer, surface finish chemical tin, wire-link vias; no galvanic isolation; basic field protection."
    rationale: "Operator: «2-сторонняя (signal), без изоляции (Recommended)»."
  - id: REQ-014
    date: 2026-12-16
    actor: operator+agent
    topic: min_track_width
    decision: "Board override min_track_width_mm = 0.5."
    rationale: "Operator: «Минимальную ширину дорожен я бы заложил побольше, хочется 0,5 мм». Must be >= derived machine minimum 0.2 mm (README §6.3)."
  - id: REQ-015
    date: 2026-12-16
    actor: operator+agent
    topic: indicator_led
    decision: "A 3.3 V power indicator LED with series resistor on the 3.3 V rail, not driven by any GPIO."
    rationale: "Operator: «Ставим LED просто как индикатор питания 3.3В»."
  - id: REQ-016
    date: 2026-12-16
    actor: operator+agent
    topic: adc_interface
    decision: "ph_orp_ise is used as-is; the controller supplies 5 V, 3.3 V, GND, SDA, SCL on the matching 5-pin connector. ADS1115 stays on ph_orp_ise at 0x48; its 4.7 kOhm I2C pull-ups are not duplicated on the controller. Firmware adaptation from PH4502C single-ended PGA +/-4.096 V to ph_orp_ise differential AIN0/AIN1 PGA=4 (+/-1.024 V) is separate and out of PCB scope."
    rationale: "Operator: «Да: ph_orp_ise как есть, прошивку адаптируем отдельно»."
  - id: REQ-017
    date: 2026-12-16
    actor: operator+agent
    topic: g4_simulation
    decision: "G4 simulation covers DC logic levels of pulls/dividers and the valve/stirrer MOSFET driver stages; bench acceptance covers power rails, fault protection and I/O (UART, I2C, buttons)."
    rationale: "Operator selected the recommended simulation/bench split."
  - id: REQ-018
    date: 2026-12-16
    actor: operator+agent
    topic: esp32_buttons
    decision: "Two tactile buttons: BOOT (GPIO0 to GND) and RESET (ESP_EN to GND), plus the ESP32 EN RC reset network."
    rationale: "Operator selected the BOOT and RESET buttons option."
  - id: REQ-019
    date: 2026-12-16
    actor: operator+agent
    topic: electrical_ratings
    decision: "External PSU 24 V, 1.5 A; stepper motor ~1 A at 24 V; valve 0.1 A at 24 V; stirrer 0.2 A at 5 V."
    rationale: "Operator: «БП 24В, 1,5А; шаговый двигатель: 24В, ~1А; клапан: 24В, 0.1А; мешалка: 5В, 0.2А» and valve confirmation."
```

## G1 approval

Record the human approval as a fenced `yaml` block with `gate: G1`,
`approved: true`, `date`, `actor`, `rationale`, `invariants_sha256` and
`invariants_md_sha256`. `pcb invariants render` prints both hashes after writing
`spec/invariants.md`; approve only after reviewing that rendering.

## Symbol glyph decision 2026-12-20

The board-local placeholder glyphs (FUSE, LED, NMOS, SCR, SW, ZENER3) were
replaced with standard geometry from official KiCad symbol snapshots and the
reference library `docs/reference/circuit_diagram_symbols_library.svg`. The local
snapshots keep the board-canonical pin map where the official part numbering
differs from the board footprint; the diagen drawing imports these snapshots as
its symbol source.

```yaml
decisions:
  - id: REQ-020
    date: 2026-12-20
    actor: operator+agent
    topic: symbol_glyphs
    decision: "Use official KiCad snapshots as the glyph source for the board-local placeholder symbols FUSE, LED, NMOS, SCR, SW and ZENER3, matching docs/reference/circuit_diagram_symbols_library.svg; keep the board-canonical pin numbers (SCR: K=1, G=2, A=3; NMOS: G=1, S=2, D=3)."
    rationale: "Operator chose official KiCad snapshots as the glyph source and the local placeholder set as the scope. The SCR physical TO-92 footprint fixes K=1/G=2/A=3 (MCR100-3), while the official BT169B geometry numbers G=2/A=1/K=3; the snapshot takes only the official triangle/cathode-bar/gate geometry and keeps the canonical pin map."
  - id: REQ-021
    date: 2026-12-20
    actor: operator+agent
    topic: limit_sensors
    decision: "The burette full/empty limit sensors are active Omron EE-SX95x-R NPN open-collector photomicrosensors powered from +3V3 (operator bench-verified; the datasheet supply range is 5-24 VDC). One 4-pin JST-XH connector J5 carries +3V3, GND, LIMIT_EMPTY and LIMIT_FULL; J6 is removed. The 10 kOhm pull-ups R7/R18 and 220 Ohm series resistors R5/R6 are retained."
    rationale: "Operator: «они активные - им требуется добавить питание +3.3В»; bench test at 3.3 V «прекрасно работает»; multimeter test confirmed an NPN open-collector output (no change signal-to-GND, 0..3.3 V signal-to-+3V3) and negligible OFF leakage at 3.3 V, so the 10 kOhm pull-ups are adequate. Operator declined +5V sensor supply as apparently risky for the ESP32 GPIO; +3.3V retained. Deviation from the datasheet 5-24 V supply range is accepted by the operator; risk: no vendor guarantee at 3.3 V."
```

## G1 approval 2026-12-27

Operator approved the rendered invariants checklist through the Question Tool.

```yaml
gate: G1
approved: true
date: 2026-12-27
actor: operator
rationale: "Operator approved the rendered G1 invariants checklist for ecotitr_main via the Question Tool."
invariants_sha256: 808c3b2e39943b344106b3cf79e388696474ed370c4db0d5f366970140e49739
invariants_md_sha256: 40ce7d37217bd40146481586947fce5a6790aaaa686729771bb80e6d1987b6b7
```

## Indicator LED connector decision 2027-01-02

```yaml
decisions:
  - id: REQ-022
    date: 2027-01-02
    actor: operator+agent
    topic: indicator_led_connector
    decision: "The 3.3 V power indicator LED is moved off-board to the enclosure and connects through a two-pin JST-XH connector J11 on the controller board. J11 pin 1 is GND (LED cathode) and pin 2 is LED_A (external LED anode side after the on-board series resistor R16 from +3V3). D5 (local LED-0805) is removed; R16 stays on the board and the indicator remains not driven by any GPIO."
    rationale: "Operator: «Проект boards/ecotitr_main/ Надо заменить LED на двухконтактный разъём. Сигнальный светодиод будет устанавливаться не на плате, а на корпусе, и подключаться к разъёму на плате». JST-XH 1x02 matches the board connector standard (TS §3.6, REQ-006) and the existing two-pin connectors J1/J3/J4."
```

## G1 approval 2027-01-02

Operator approved the updated rendered invariants checklist through the Question Tool.

```yaml
gate: G1
approved: true
date: 2027-01-02
actor: operator
rationale: "Operator approved the updated G1 invariants checklist for the indicator LED connector change via the Question Tool."
invariants_sha256: abdbd3db8919f66755905adc9a15cf34b40ed30370491975f3305a8c4e4a39dc
invariants_md_sha256: ab4aaa0f8b92351fb654e8306350e5bfc06a40e5304dbe7abf54b511bc89fc66
```

## G2 approval 2027-01-02

Operator approved the current BOM hashes through the Question Tool.

```yaml
gate: G2
approved: true
date: 2027-01-02
actor: operator
rationale: "Operator approved the current G2 BOM selected/candidates hashes via the Question Tool."
selected_sha256: 4b140bad452842f610bb24c65ff541c7ed4fd074f54ab4ebe0742b04446cd10d
candidates_sha256: de33f18bb5fbe6c85230dcc2b62cd18c72ff323de667d387da768e4e9a69fc56
```

## G1 re-approval 2027-01-02

Operator approved the corrected INV-008/INV-010 and refreshed checklist through the Question Tool.

```yaml
gate: G1
approved: true
date: 2027-01-02
actor: operator
rationale: "Operator approved the refreshed G1 invariants checklist after INV-008/INV-010 were corrected to the RECOM R-78E module topology via the Question Tool."
invariants_sha256: 8105830596ae94b3d8f96d37cc059418606f1221161bc8331ae57624890ccda8
invariants_md_sha256: 99eadc4e18e92f921db409fac263181ffd59536628d7e332a3d32c0c224060b3
```

## G3 approval 2027-01-02

Operator approved the updated schematic image and sidecar through the Question Tool after `R16` and `J11` were grouped in `led_out`.

```yaml
gate: G3
approved: true
date: 2027-01-02
actor: operator
rationale: "Operator approved the G3 schematic with R16 and J11 together in led_out, LED_A connected by a matched label pair, and no title or text overlaps, via the Question Tool."
schematic_sha256: b52810657fff20a9498a26aeaf73ff03bf1a5f879ba3a54f34199e37ef31ec8b
netlist_sha256: f6cf91c2e0c604462f39feb4f799bb535d98f159fd2e2bddad980778e849c8f2
svg_sha256: 2a94bd7b40b1d2f4c2ca00d2c7c63dcf8304424d55d4f139b2a2370bb810d7df
schematic_json_sha256: ed053c935043507b9826f79c7ef54365ce8f67208d024128d5370649caf6fc98
```

## G5 approval 2027-01-02

The operator explicitly approved routing candidate `w5_p15_sequential_noopt`
(38 vias, 2277.417 mm copper, 267 bends) from run `20270102-0645` for
promotion and commit. G-Parity, layout invariants, effective minima and DRC pass
with 0 errors and 0 unconnected; the 102 warnings are justified for the milled
two-sided process.

```yaml
gate: G5
approved: true
date: 2027-01-02
actor: operator
rationale: "Operator: «Ладно, примем пока данного кандидата. Делай ему промоушен и делай коммит всех изменений». Promoted clean 38-via routing candidate w5_p15_sequential_noopt; G-Parity, layout invariants and DRC pass with 0 errors, 0 unconnected."
board_sha256: 82237f7fccffa9cb5d2aebc5ddcbaf8181b310c5d0c58626a5b742b695ffa31b
svg_sha256: 591513392a779c9c20f0054db34be958bd2fe10a04a69b7a6dea00d79a9b85ef
constraints_sha256: bc14729fca2c40e7218b64013f302c3704fe2afe94605c786cd169090ee0087e
```
