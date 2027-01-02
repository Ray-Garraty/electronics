# Technical specification: ecotitr_main — EcoTiter titrator controller board

Status: approved by operator (2026-12-16); Stage 0 baseline
Owner: operator. The harness never invents requirements.

## 1. Purpose and boundaries

### 1.1 Purpose
The board is the main controller of the EcoTiter laboratory titrator module. It
hosts an ESP32-WROOM-32E module that runs the EcoTiter firmware, drives the
titrant-stepper through a TMC2209 stepstick socket, switches a 24 V solenoid
valve, switches a 5 V DC stirrer, reads two limit switches and a DS18B20
temperature sensor, exposes UART2 to a Raspberry Pi client and UART0 to an
external USB-UART adapter, and supplies power (24 V input, on-board 5 V and
3.3 V rails) and I2C to the separate existing pH/ORP analog front-end board
`boards/ph_orp_ise/`.

### 1.2 In scope
- Controller board: ESP32-WROOM-32E (classic ESP32-D0WD-V3, PSRAM=0) soldered
  on the board; BOOT/RESET buttons and EN reset network; power-on indicator LED
  connector for an external chassis-mounted LED.
- TMC2209 stepstick socket (step/dir only) and 4-wire motor connector.
- Solenoid valve driver (24 V, 0.1 A coil) and stirrer driver (5 V, 0.2 A DC).
- Two active limit-sensor inputs (NPN open collector), DS18B20 input, UART2
  (RPi) and UART0 (external USB-UART adapter) connectors.
- I2C + power connector to `boards/ph_orp_ise/` (5 V, 3.3 V, GND, SDA, SCL).
- Single 24 V DC input with fuse and reverse-polarity protection; on-board
  step-down converters for 5 V and 3.3 V; rail overcurrent/short-circuit and
  overvoltage fail-safe protection.
- Two-sided milled PCB, 100 x 70 mm, four Ø3 mm corner holes.

### 1.3 Out of scope
- The pH/ORP analog front-end itself (BNC, high-impedance buffer, REF3025,
  TLC4502, ADS1115) — it is the separate existing board `boards/ph_orp_ise/`.
- Firmware changes, including the ADS1115 configuration adaptation to
  `ph_orp_ise` (differential AIN0/AIN1, PGA=4) — separate task.
- External USB-UART adapter, PSU, enclosure, cables, stepper motor, valve,
  stirrer and temperature probe.
- Galvanic isolation (deliberately absent in this iteration).
- Mechanical design beyond the board outline and mounting holes; silkscreen
  (the milled process exports no mask or silk).

### 1.4 Definitions and sources
- **ph_orp_ise** — the separate analog front-end board in
  `boards/ph_orp_ise/`; its 5-pin interface (J1) is pin 1 `+5V`, pin 2 `+3V3`,
  pin 3 `GND`, pin 4 `SDA`, pin 5 `SCL` (`boards/ph_orp_ise/spec/ts.md`
  §3.1–3.3 and `design/circuit.yaml`).
- **stepstick** — TMC2209 stepper driver module in a 2x8, 2.54 mm socket.
- **full/empty limit** — active NPN open-collector photomicrosensor (Omron
  EE-SX95x-R) powered from +3V3 (operator bench-verified; datasheet range
  5–24 V, deviation in `spec/decisions.md`); output sinks to GND at the
  limit; ESP32 input active LOW.
- **valve input/output** — GPIO14 LOW = input (default, de-energised);
  HIGH = output (energised).
- **stirrer** — 5 V DC load; ON = MOSFET conducts (GPIO23 active HIGH).
- Product/hardware requirements: `ecotiter_firmware/docs/specs/hardware.md`
  (pin SSOT §3.8, GPIO constraints §2, per-component wiring §3) and
  `ecotiter_firmware/README.md`. Where an operator decision in
  `spec/decisions.md` overrides `hardware.md` (valve coil is 24 V, not 5 V;
  analog front-end is the separate `ph_orp_ise` board), the operator decision
  wins.
- Machine/profile: `lib/machine/cnc3020/limits.yaml`, `inventory.yaml`,
  `board.yaml`; derivations are owned by `README.md` §6.2.
- Component parameters and tolerances: selected part datasheets (Stage 2).
  ESP32 facts verified against Espressif *ESP32-WROOM-32E & ESP32-WROOM-32UE
  Datasheet* v2.1, *ESP32 Series Datasheet* v5.3, and *ESP32 Hardware Design
  Guidelines* (see `spec/decisions.md` datasheet verification record).

## 2. Signal and electrical requirements

### 2.1 MCU, strapping and control
- MCU is a soldered **ESP32-WROOM-32E** module (classic ESP32-D0WD-V3,
  PSRAM=0, 4 MB flash). Stage 2 selection MUST pick a non-PSRAM variant
  (e.g. ESP32-WROOM-32E-N4 or -H4; NOT an N4R2/R2 variant whose GPIO16 is
  occupied by PSRAM; WROOM datasheet Table 1 and Table 3 note 3). 3.3 V
  supply. Decoupling per WROOM datasheet §9 Peripheral Schematics:
  22 µF + 0.1 µF on VDD33, placed close to the module supply pin. Antenna
  placement/keep-out: place the antenna outside the board or at the board
  edge with a copper/component-free keep-out under the antenna per WROOM
  datasheet §3.1/§11 and ESP32 Hardware Design Guidelines (antenna clearance
  inside the housing at least 15 mm in all directions recommended).
- **GPIO0 (BOOT)**: external 10 kΩ pull-up to 3V3 and a tactile BOOT button
  to GND; GPIO0 is never pulled LOW at reset except by the button. SPI boot
  needs GPIO0 = 1; Joint Download Boot needs GPIO0 = 0 and GPIO2 = 0
  (WROOM datasheet Table 6); GPIO0 has an internal pull-up by default.
- **ESP_EN (RESET)**: EN RC reset network per WROOM datasheet §9 (R = 10 kΩ
  pull-up to 3V3, C = 1 µF to GND; adjust per power-up timing §4.6) and a
  tactile RESET button to GND (`REQ-018`). EN must not be left floating
  (WROOM datasheet Table 3).
- **Strapping/forbidden pins**: GPIO2 unused, no external pull, no LED on
  GPIO2 (internal pull-down default 0, which with GPIO0 = 0 selects Joint
  Download Boot); GPIO5 unused, no external pull (internal pull-up default);
  GPIO12 unused, no pull-up, never driven HIGH at reset (internal pull-down
  default MTDI = 0 selects VDD_SDIO = VDD3P3_RTC 3.3 V; WROOM datasheet §4.2
  and §9 note); GPIO15 unused, no external pull (internal pull-up default
  MTDO = 1 keeps U0TXD boot printing enabled, WROOM datasheet Table 7);
  GPIO6–11 are connected to the module's internal SPI flash and are not
  brought out (module pins 17–22 NC; WROOM datasheet Table 3 note 2); GPIO13
  unused. Module pins 17–22 and 32 are NC.
- **Input-only pins**: GPIO34–39 have no output driver and no internal
  pull-up/pull-down (ESP32 Series Datasheet §2.3.1); EMPTY on GPIO35
  therefore requires the external pull-up R7. FULL on GPIO32 also has the
  external pull-up R18 (the sensor output is open-collector).
- **GPIO1/GPIO3 (UART0 console)**: GPIO3 must not be configured by firmware;
  no pull-up, pull-down or load is placed on GPIO3 on the board (`hardware.md`
  §2.3).
- **Pin allocation (single source: `hardware.md` §3.8)**:

| Function | GPIO | Direction/logic | Pull / conditioning |
|---|---|---|---|
| Stepper STEP (TMC2209) | GPIO25 | output pulse | — |
| Stepper DIR (TMC2209) | GPIO26 | output | — |
| Stepper EN (TMC2209) | GPIO27 | output, active LOW | external 10 kΩ to 3V3 |
| Limit FULL | GPIO32 | input, active LOW, falling | 10 kΩ to 3V3 (R18), 220 Ω series (R5); NPN OC sensor |
| Limit EMPTY | GPIO35 | input, active LOW, falling | 10 kΩ to 3V3 (R7), 220 Ω series (R6); NPN OC sensor |
| Solenoid valve | GPIO14 | output, LOW=input, HIGH=output | gate pull-down 10 kΩ to GND |
| Stirrer relay/MOSFET | GPIO23 | output, active HIGH | external 10 kΩ to GND |
| DS18B20 temperature | GPIO33 | bidirectional 1-Wire | external pull-up to 3V3 (4.7 kΩ typical); firmware internal pull-up enabled |
| I2C SDA (to ph_orp_ise) | GPIO18 | bidirectional I2C, 3.3 V | pull-ups on ph_orp_ise only (4.7 kΩ) |
| I2C SCL (to ph_orp_ise) | GPIO19 | bidirectional I2C, 3.3 V | pull-ups on ph_orp_ise only (4.7 kΩ) |
| UART2 U2RXD (RPi TX) | GPIO16 | input, 3.3 V | external 10 kΩ to 3V3 |
| UART2 U2TXD (RPi RX) | GPIO17 | output, 3.3 V | series 100–330 Ω at ESP32 end |

- All logic signals are 3.3 V CMOS; no 5 V signal is routed to any GPIO; 24 V
  is not routed to any logic pin (`hardware.md` §5). Logic thresholds from the
  ESP32 datasheet: VIH ≥ 0.75 × VDD = 2.475 V, VIL ≤ 0.25 × VDD = 0.825 V at
  VDD = 3.3 V; recommended VDD range 3.0–3.6 V (WROOM datasheet Table 14).

### 2.2 Stepper motor interface
- TMC2209 stepstick module in a 2x8, 2.54 mm socket; VREF potentiometer on
  the module; step/dir mode only, no UART (phase-08, `hardware.md` §3.1).
- STEP/DIR/EN on GPIO25/26/27; EN active LOW with external 10 kΩ pull-up to
  3V3 so the driver is disabled through reset and before firmware init.
- VMOT = 24 V rail; local decoupling per the selected stepstick module
  datasheet; motor connector J2 (4-pin) wired to the module's motor phase
  outputs. Operator motor rating: ~1 A at 24 V.
- Current is set by the module VREF potentiometer (runbook procedure); no
  logic signal carries 24 V.

### 2.3 Solenoid valve interface
- Operator-confirmed valve: 24 V coil, 0.1 A (overrides `hardware.md` §5,
  which listed 5 V). GPIO14 LOW = input (default, de-energised), HIGH = output
  (energised) (`hardware.md` §3.2).
- On-board low-side N-MOSFET with flyback diode across the coil to `+24V`;
  gate series resistor and 10 kΩ gate pull-down to GND so the valve is off
  during reset/high-Z. MOSFET and diode rated for 24 V / 0.1 A with margin.
- Valve branch is protected against overload/short (see §2.9, §3.3).

### 2.4 Stirrer interface
- Operator-confirmed load: 5 V DC stirrer, 0.2 A. GPIO23 active HIGH
  (`hardware.md` §3.9); external 10 kΩ pull-down to GND holds the stirrer OFF
  during reset/high-Z.
- On-board low-side N-MOSFET with flyback diode across the load to `+5V`;
  gate series resistor; MOSFET and diode rated for 5 V / 0.2 A with margin.
- Stirrer branch is protected against overload/short (see §2.9, §3.2).

### 2.5 Limit sensors
- Two active NPN open-collector photomicrosensors (Omron EE-SX95x-R) powered
  from `+3V3` (operator bench-verified; the datasheet range is 5–24 VDC — the
  deviation and risk are recorded in `spec/decisions.md`). The sensor output
  sinks to GND when the flag is at the limit; the unused output is isolated at
  the cable.
- One 4-pin JST-XH connector J5: pin 1 `+3V3`, pin 2 `GND`, pin 3
  `LIMIT_EMPTY`, pin 4 `LIMIT_FULL`; both sensors share the supply and ground
  pair.
- **FULL** on GPIO32: external 10 kΩ pull-up R18 to 3V3 and 220 Ω series R5.
- **EMPTY** on GPIO35: input-only pin with no internal pull; external 10 kΩ
  pull-up R7 to 3V3 and 220 Ω series R6.
- Idle (sensor output off) level HIGH ≥ VIH; active (output sinking) level
  LOW ≤ VIL. The 10 kΩ pull-ups are retained by operator decision after bench
  measurement at 3.3 V (the datasheet 0.5 mA OFF current applies to the
  5–24 V load range and is not representative at 3.3 V). Wire-break on the
  signal reads idle HIGH; no hardware detection.
- Basic series protection is allowed only if the idle/active levels remain
  within the stated bands.

### 2.6 Temperature sensor
- DS18B20 on GPIO33, 1-Wire via the firmware UART1 backend (`hardware.md`
  §3.4); sensor is optional (absent reports `temp: null`).
- External 4.7 kΩ pull-up to 3V3 (typical per DS18B20 datasheet; allowed by
  `hardware.md` §3.4). 3-pin connector: `+3V3`, `DS18B20_DATA`, `GND`.

### 2.7 I2C and ph_orp_ise interface
- 5-pin connector matching `ph_orp_ise` J1: pin 1 `+5V`, pin 2 `+3V3`,
  pin 3 `GND`, pin 4 `SDA` (GPIO18), pin 5 `SCL` (GPIO19).
- 3.3 V open-drain I2C at up to 400 kHz; ADS1115 on `ph_orp_ise` at address
  0x48. I2C pull-ups (4.7 kΩ) are on `ph_orp_ise` only; the controller board
  adds no pull-ups on SDA/SCL (`REQ-016`).
- The controller supplies `+5V` (analog) and `+3V3` (digital) to the
  `ph_orp_ise` interface (`ph_orp_ise` TS §3.1). One common ground return;
  no separate analog ground domain on the controller board.
- Firmware ADS1115 configuration adaptation is out of scope (`REQ-016`).

### 2.8 UART interfaces
- **UART2 to Raspberry Pi** (3.3 V CMOS, 115200 8N1, cross-over): 3-pin
  JST-XH: pin 1 `U2RXD` (GPIO16 input; from RPi GPIO14/TX), pin 2 `U2TXD`
  (GPIO17 output; to RPi GPIO15/RX), pin 3 `GND`. GPIO16 has an external
  10 kΩ pull-up to 3V3; GPIO17 has a series resistor 100–330 Ω at the ESP32
  end (`hardware.md` §3.8). RS-232 levels require an external transceiver;
  a 5 V client requires external level shifting.
- **UART0 console** (3.3 V, 115200 8N1): 3-pin JST-XH: pin 1 `U0TXD`
  (GPIO1), pin 2 `U0RXD` (GPIO3), pin 3 `GND`; external 3.3 V USB-UART
  adapter. No pull-up/pull-down/load on GPIO3; no USB connector or bridge on
  the board (`REQ-005`, `hardware.md` §2.3).

### 2.9 Field protection and experimental-use robustness
- No galvanic isolation (`REQ-013`).
- The device is experimental and may be modified live; any field connector,
  secondary rail or switched output must be assumed shortable/overloadable
  during operation (`REQ-011`). Requirements:
  - Every secondary rail (5 V, 3.3 V) and every switched output branch
    (valve 24 V, stirrer 5 V) is individually current-limited or fused so a
    short does not damage the ESP32 or MOSFETs and is recoverable (resettable
    fuse/hiccup preferred; replaceable fuse otherwise).
  - The 3.3 V rail must be fail-safe against a converter input-to-output
    short (24 V pass-through) per §3.3 — do not rely on a lone linear
    regulator.
  - Exposed inputs (limit sensors, DS18B20, UARTs) include basic series
    protection/clamps consistent with the logic bands in §2.1; pull-up and
    polarity requirements in §2.5–§2.8 are preserved.
  - 24 V is never routed to a 3.3 V logic net; keep the machine's derived
    clearances (README §6.2).

## 3. Power distribution and connectors

### 3.1 Power input
- Single 24 V DC input on a 2-pin JST-XH connector: pin 1 `+24V`, pin 2 `GND`.
- External PSU rated 24 V / 1.5 A (operator). Derived input current budget
  ≈ 1.25 A (motor ~1 A + valve 0.1 A + converter input ~0.15 A), within the
  PSU rating.
- Series fuse on the 24 V input (resettable preferred) rated above the maximum
  operating input current and within the PSU capability; reverse-polarity
  protection (P-MOSFET or diode) that is not damaged by a reversed supply;
  input bulk decoupling (`REQ-009`, `REQ-019`).

### 3.2 5 V rail
- On-board step-down converter from the 24 V input produces `+5V`
  (`REQ-010`).
- Loads: stirrer 0.2 A, `ph_orp_ise` analog 5 V (TLC4502 ~2.5 mA + REF3025
  ~42 µA per `ph_orp_ise` TS §3.1); headroom for the selected converter.
- The 5 V converter is selected for overload/short-circuit protection; the
  stirrer branch has its own resettable fuse/current limit and bulk
  decoupling (`REQ-011`). 5 V is not routed to any ESP32 GPIO.

### 3.3 3.3 V rail and fault protection
- On-board step-down converter from the 24 V input produces `+3V3`
  (`REQ-010`), sized for the ESP32-WROOM-32E plus logic loads (DS18B20, limit
  sensors 2 × 15 mA max, limit pull-ups, external power LED via J11, TMC2209 logic interface,
  `ph_orp_ise` digital 3.3 V).
  The module datasheet requires the external supply to deliver at least
  0.5 A (WROOM datasheet Table 14) and the peak RF current is 379 mA in
  802.11b TX (Table 16); the 3.3 V converter and traces are sized for at
  least 0.5 A plus the logic loads.
- Fault-protection requirements (`REQ-011`):
  - The selected 3.3 V converter datasheet MUST document output
    overcurrent/short-circuit protection (current limit and/or hiccup); it
    must limit or shut off the output on overload/short-circuit.
  - A series fuse (resettable or replaceable) is placed on the 3.3 V branch
    between the converter and the loads.
  - A shunt overvoltage clamp (TVS/Zener/SCR crowbar) on the 3.3 V rail plus
    the series fuse must keep the rail below the ESP32 absolute maximum VDD
    (3.6 V, WROOM datasheet Table 13) or open the fuse under a regulator
    input-to-output short (24 V pass-through). The clamp and fuse must
    survive the fault until clearing.
  - After fault removal the rail recovers (hiccup/resettable fuse) or the
    fuse is replaced; the ESP32 and logic must not be damaged.
- Bulk/decoupling at ESP32 per ESP32 hardware design guidelines.

### 3.4 Power indicator
- External chassis-mounted power LED connects through the two-pin JST-XH
  connector J11 with series resistor R16 from `+3V3` to GND, always lit when
  3.3 V is present; not driven by any GPIO (`REQ-015`, `REQ-022`). Current
  limited (typical 1–5 mA; exact resistor/LED at Stage 2). J11 pin 1 is GND
  (LED cathode) and pin 2 is the LED anode side after R16.

### 3.5 Pull-ups and logic levels
| Signal | Conditioning on this board | Source |
|---|---|---|
| FULL (GPIO32) | firmware internal pull-up; no external pull required | `hardware.md` §3.3 |
| EMPTY (GPIO35) | external 10 kΩ to 3V3 (4.5–20 kΩ allowed) | `hardware.md` §3.3 |
| TMC2209 EN (GPIO27) | external 10 kΩ to 3V3 | `hardware.md` §3.1 |
| Valve gate (GPIO14) | 10 kΩ to GND; series gate resistor | `REQ-007` |
| Stirrer gate (GPIO23) | 10 kΩ to GND; series gate resistor | `hardware.md` §3.9 |
| DS18B20 data (GPIO33) | external 4.7 kΩ to 3V3 | `hardware.md` §3.4 |
| SDA/SCL (GPIO18/19) | no pull-ups here; 4.7 kΩ on `ph_orp_ise` | `REQ-016` |
| U2RXD (GPIO16) | external 10 kΩ to 3V3 | `hardware.md` §3.8 |
| U2TXD (GPIO17) | series 100–330 Ω | `hardware.md` §3.8 |
| U0RXD (GPIO3) | no pulls, no loads; external 3.3 V adapter | `hardware.md` §2.3 |
| BOOT (GPIO0) | 10 kΩ to 3V3; button to GND | `REQ-018` |
| ESP_EN | RC reset network + RESET button to GND | `REQ-018` |

- All logic is 3.3 V CMOS. ESP32 datasheet thresholds at VDD = 3.3 V:
  VIH ≥ 2.475 V, VIL ≤ 0.825 V.

### 3.6 Connector list and pinouts
All field connectors are JST-XH 2.54 (`REQ-006`); the TMC2209 socket is a
2x8, 2.54 mm header socket. Pinouts below are the design proposal; they are
fixed at Stage 3 and protected by invariants.

| Ref | Function | Pins | Pinout |
|---|---|---|---|
| J1 | 24 V input | 2 | 1 `+24V`, 2 `GND` |
| J2 | Stepper motor | 4 | coil A pair (1, 2), coil B pair (3, 4) to TMC2209 module motor outputs |
| J3 | Solenoid valve | 2 | 1 `+24V`, 2 switched low side (MOSFET drain) |
| J4 | Stirrer (5 V DC) | 2 | 1 `+5V`, 2 switched low side (MOSFET drain) |
| J5 | Limit FULL+EMPTY (powered) | 4 | 1 `+3V3`, 2 `GND`, 3 `LIMIT_EMPTY`, 4 `LIMIT_FULL` |
| J7 | DS18B20 | 3 | 1 `+3V3`, 2 `DS18B20_DATA`, 3 `GND` |
| J8 | UART2 to RPi | 3 | 1 `U2RXD`, 2 `U2TXD`, 3 `GND` |
| J9 | UART0 adapter | 3 | 1 `U0TXD`, 2 `U0RXD`, 3 `GND` |
| J10 | ph_orp_ise interface | 5 | 1 `+5V`, 2 `+3V3`, 3 `GND`, 4 `SDA`, 5 `SCL` |
| J11 | Power indicator LED (external chassis-mounted) | 2 | 1 `GND` (LED cathode), 2 LED anode (via R16 from `+3V3`) |

- TMC2209 socket: standard 2x8 stepstick pinout per the selected module
  datasheet (Stage 2); STEP/DIR/EN, VMOT `+24V`, GND, logic supply per module
  datasheet.
- Milled process exports no silkscreen; pinout documentation belongs to the
  Stage 8 runbook.
- Draft net names for the design contract: `+24V`, `+5V`, `+3V3`, `GND`,
  `STEP_STEP`, `STEP_DIR`, `STEP_EN`, `LIMIT_FULL`, `LIMIT_EMPTY`,
  `VALVE_CTRL`, `VALVE_LOW`, `STIR_CTRL`, `STIR_LOW`, `DS18B20_DATA`,
  `I2C_SDA`, `I2C_SCL`, `U2RXD`, `U2TXD`, `U0TXD`, `U0RXD`, `ESP_EN`,
  `BOOT0`.

## 4. Mechanics, material and process

### 4.1 Envelope and mounting
- Board envelope 100 × 70 mm (`parsed-spec`), four Ø3 mm corner holes for
  M3 mounting/registration (`REQ-012`).
- ESP32-WROOM-32E module is 18.0 × 25.5 × 3.1 mm (WROOM datasheet Table 1)
  and fits the 100 × 70 mm envelope. Place the module with the antenna
  outside the board or at the board edge with a copper/component-free keep-out
  under the antenna per WROOM datasheet §3.1/§11 and ESP32 Hardware Design
  Guidelines. The land pattern has 38 perimeter pads at 1.27 mm pitch
  (WROOM datasheet §11.1); with the 0.5 mm minimum track and derived
  clearance, do not route between adjacent module pads — fan out outward.
  Module EPAD (pin 39 in the land pattern) follows the datasheet land
  pattern; soldering EPAD to GND is optional for thermal performance
  (WROOM datasheet §9 note).
- Connectors at board edges with cable access.
- Board height is not constrained in this iteration (no enclosure specified).

### 4.2 Substrate and process
- Material from `board.yaml`: FR-4, 1.5 mm, 18 µm copper per side, 2 sides,
  back copper = `signal`, surface finish chemical tin.
- Process `milled_two_sided` on the CNC3020 profile; wire-link vias; no
  solder mask or silkscreen (milled process, README §3 Stage 6).
- Board override `min_track_width_mm = 0.5` (`REQ-014`), >= derived machine
  minimum 0.2 mm (README §6.3); derived isolation clearance and annular-ring
  minima from the machine profile apply unchanged.
- No galvanic isolation; one common `GND` net (`REQ-013`).

### 4.3 Environment
- Laboratory, non-condensing environment; no conformal coating required for
  this board. Exact operating temperature range is not specified (see §6.7).

## 5. Verifiable requirements

### 5.1 G4 simulation plan
Simulation (`ngspice`) verifies DC logic levels and the valve/stirrer driver
stages, per `REQ-017`. The Stage 4 testbench lives at `sim/testbench.sp` and
uses equivalent pull-up/divider/MOSFET networks with ideal 3.3 V / 5 V / 24 V
sources. Bands: pull-up nodes to the 3.3 V rail are checked against the ESP32
datasheet recommended VDD range 3.0–3.6 V; active-LOW nodes against VIL ≤
0.825 V (0.25 × VDD, ESP32 datasheet); U2TXD short current against 3.3 V /
100 Ω = 0.033 A minimum series resistor (`hardware.md` §3.8); MOSFET
gate-off and drain-on bands are acceptance targets confirmed against the
selected MOSFET datasheet at Stage 2.

| id | ts_clause | measured quantity | band |
|---|---|---|---|
| SIM-001 | TS §2.2 | `v_en_idle` — STEP_EN pulled-high idle level | 3.0–3.6 V |
| SIM-002 | TS §2.5 | `v_empty_idle` — EMPTY limit idle level, sensor output off | 3.0–3.6 V |
| SIM-003 | TS §2.5 | `v_empty_active` — EMPTY limit output sinking (Vce ≤ 0.4 V) | 0–0.825 V |
| SIM-004 | TS §2.8 | `v_u2rx_idle` — U2RXD idle level, client absent | 3.0–3.6 V |
| SIM-005 | TS §2.8 | `i_u2tx_short` — U2TXD short current via series R | ≤ 0.033 A |
| SIM-006 | TS §2.6 | `v_ds_data_idle` — DS18B20 data idle level | 3.0–3.6 V |
| SIM-007 | TS §2.4 | `v_stir_gate_off` — stirrer gate undriven level | 0–0.5 V |
| SIM-008 | TS §2.4 | `v_stir_drain_on` — stirrer MOSFET on at 0.2 A | 0–0.5 V |
| SIM-009 | TS §2.3 | `v_valve_gate_off` — valve gate undriven level | 0–0.5 V |
| SIM-010 | TS §2.3 | `v_valve_drain_on` — valve MOSFET on at 0.1 A | 0–0.5 V |
| SIM-011 | TS §2.1 | `v_boot_idle` — BOOT/GPIO0 idle high | 3.0–3.6 V |
| SIM-012 | TS §2.1 | `v_boot_active` — BOOT pressed (GPIO0 low) | 0–0.825 V |

### 5.2 Bench acceptance
Bench checks are operator-recorded; they do not replace G4.
- **Rails**: 3.3 V measured at ESP32 supply 3.0–3.6 V (ESP32 datasheet);
  5 V measured at J4/J10 4.75–5.25 V (target, confirm with `ph_orp_ise` 5 V
  loads); 24 V input present; 24 V input current at full expected load
  (motor + valve + converters) ≤ 1.5 A PSU rating.
- **3.3 V overload/short**: applying a short or overload to the 3.3 V rail
  causes current limit/hiccup or fuse opening; after removal the rail
  recovers or the fuse is replaced; ESP32 and logic are not damaged. Perform
  safely on a spare/dummy load if destructive.
- **3.3 V fail-safe against 24 V pass-through**: inject 24 V into the 3.3 V
  rail through a current-limited source (simulating a regulator
  input-to-output short) with a dummy load in place of the ESP32; the clamp
  keeps the node ≤ 3.6 V or the fuse opens; clamp/fuse survive the fault
  duration.
- **Secondary-branch shorts**: short the valve (J3), stirrer (J4) and
  supply/interface branches one at a time; each trips its fuse/limiter and
  recovers (or fuse replaced); no damage to ESP32, MOSFETs or `ph_orp_ise`.
- **Logic levels**: at connectors, FULL/EMPTY idle HIGH ≥ 2.475 V and
  actuated LOW ≤ 0.825 V; DS18B20 data idle HIGH ≥ 2.475 V; U2RXD idle HIGH
  ≥ 2.475 V; BOOT idle HIGH ≥ 2.475 V and pressed LOW ≤ 0.825 V; STEP_EN
  idle HIGH ≥ 2.475 V; valve/stirrer gate idle LOW ≤ 0.5 V.
- **Drivers**: with GPIO14 LOW valve off and HIGH valve on (24 V / 0.1 A);
  with GPIO23 LOW stirrer off and HIGH stirrer on (5 V / 0.2 A); verify
  flyback diode polarity and MOSFET drain levels.
- **UART0**: data exchange at 115200 8N1 with an external 3.3 V USB-UART
  adapter on J9; GPIO3 not loaded.
- **UART2**: data exchange at 115200 8N1 with a 3.3 V RPi UART/adapter on J8,
  TX/RX crossed; GPIO16 pull-up and GPIO17 series resistor present.
- **I2C**: with `ph_orp_ise` connected, ADS1115 responds at 0x48 at 100 and
  400 kHz; SDA/SCL idle HIGH; controller board has no extra pull-ups.
- **Buttons/LED**: BOOT held during reset enters ROM download through the
  external adapter; RESET restarts the ESP32; external power LED on J11 lit
  when 3.3 V is present.
- **Rail currents**: 5 V and 3.3 V load currents within the selected
  converters' ratings and the 1.5 A PSU budget.

### 5.3 Machine-readable parsed specification
```yaml parsed-spec
schema_version: 1
board_envelope_mm:
- 100
- 70
simulation:
  testbench: sim/testbench.sp
  metrics:
  - id: SIM-001
    ts_clause: TS §2.2
    statement: TMC2209 EN idle level is pulled HIGH through 10 kOhm to 3V3
    analysis: dc
    measure: v_en_idle
    min: 3.0
    max: 3.6
    unit: V
  - id: SIM-002
    ts_clause: TS §2.5
    statement: EMPTY limit idle level is pulled HIGH through 10 kOhm to 3V3 with
      the sensor output off
    analysis: dc
    measure: v_empty_idle
    min: 3.0
    max: 3.6
    unit: V
  - id: SIM-003
    ts_clause: TS §2.5
    statement: EMPTY limit output sinking to GND (Vce <= 0.4 V) reads below ESP32 VIL
    analysis: dc
    measure: v_empty_active
    min: 0.0
    max: 0.825
    unit: V
  - id: SIM-004
    ts_clause: TS §2.8
    statement: U2RXD idle level with client absent is pulled HIGH through 10 kOhm
    analysis: dc
    measure: v_u2rx_idle
    min: 3.0
    max: 3.6
    unit: V
  - id: SIM-005
    ts_clause: TS §2.8
    statement: U2TXD series resistor bounds the short-circuit current
    analysis: dc
    measure: i_u2tx_short
    min: null
    max: 0.033
    unit: A
  - id: SIM-006
    ts_clause: TS §2.6
    statement: DS18B20 data idle level is pulled HIGH through 4.7 kOhm
    analysis: dc
    measure: v_ds_data_idle
    min: 3.0
    max: 3.6
    unit: V
  - id: SIM-007
    ts_clause: TS §2.4
    statement: Stirrer MOSFET gate is held LOW by 10 kOhm pull-down when undriven
    analysis: dc
    measure: v_stir_gate_off
    min: 0.0
    max: 0.5
    unit: V
  - id: SIM-008
    ts_clause: TS §2.4
    statement: Stirrer MOSFET drain is LOW when GPIO23 is HIGH at 0.2 A
    analysis: dc
    measure: v_stir_drain_on
    min: 0.0
    max: 0.5
    unit: V
  - id: SIM-009
    ts_clause: TS §2.3
    statement: Valve MOSFET gate is held LOW by 10 kOhm pull-down when undriven
    analysis: dc
    measure: v_valve_gate_off
    min: 0.0
    max: 0.5
    unit: V
  - id: SIM-010
    ts_clause: TS §2.3
    statement: Valve MOSFET drain is LOW when GPIO14 is HIGH at 24 V / 0.1 A
    analysis: dc
    measure: v_valve_drain_on
    min: 0.0
    max: 0.5
    unit: V
  - id: SIM-011
    ts_clause: TS §2.1
    statement: BOOT/GPIO0 idle level is pulled HIGH through 10 kOhm
    analysis: dc
    measure: v_boot_idle
    min: 3.0
    max: 3.6
    unit: V
  - id: SIM-012
    ts_clause: TS §2.1
    statement: BOOT button pressed pulls GPIO0 below ESP32 VIL
    analysis: dc
    measure: v_boot_active
    min: 0.0
    max: 0.825
    unit: V
```

## 6. Open questions
- 6.1 PSU output tolerance/model: operator gave 24 V / 1.5 A; output tolerance
  is not specified. Select converter input range against the actual PSU
  datasheet at Stage 2.
- 6.2 Valve actuator assumption: single-coil solenoid, GPIO14 HIGH energises
  output and LOW de-energises (with on-board low-side MOSFET + flyback per
  `REQ-007`). If the actual latching valve requires polarity reversal, raise
  it before Stage 3.
- 6.3 ESP32-WROOM-32E exact orderable code (non-PSRAM N4/H4) and TMC2209
  stepstick variant: exact module pinout, logic-supply pin and local
  decoupling are confirmed from the selected module datasheet at Stage 2;
  reject R2/PSRAM variants (GPIO16 occupied) and fix the socket pinout from
  that datasheet.
- 6.4 Connector pinouts in §3.6 are proposals; confirm against the mating
  harness at Stage 3 and encode as invariants.
- 6.5 DS18B20 external pull-up 4.7 kΩ is a typical datasheet value; confirm
  at Stage 2.
- 6.6 Exact protection components (buck regulators, fuse ratings, crowbar/TVS,
  MOSFETs) are selected at Stage 2 with datasheet evidence; §3.3 bands are
  verified on the bench. Resettable fuses preferred.
- 6.7 Operating temperature range and enclosure height constraints are not
  specified; standard non-condensing laboratory environment assumed.
- 6.8 `ecotiter_firmware/docs/specs/hardware.md` §3.5 still describes the
  PH4502C/ADS1115 analog chain on the controller board; it must be reconciled
  with `ph_orp_ise` (differential AIN0/AIN1, PGA=4, 0x48) outside this PCB
  project.
- 6.9 No silkscreen on milled boards; connector pinout labels belong to the
  Stage 8 runbook.
- 6.10 UART0 lines are direct to J9 with no pulls/loads; optional series
  protection on U0TXD/U0RXD is not required (GPIO3 must stay unloaded).
- 6.11 `ecotiter_firmware/docs/specs/hardware.md` §2.2 states MTDO (GPIO15)
  boot log on U0TXD is enabled at LOW, whereas the WROOM datasheet Table 7
  says U0TXD printing is enabled at MTDO = 1 (the internal pull-up default).
  The board leaves GPIO15 unconnected, so the default pull-up keeps boot
  printing enabled; the firmware document should be corrected.
- 6.12 Module land pattern: 1.27 mm pitch with 0.9 mm-wide pads (WROOM
  datasheet §11.1 Figure 13); confirm the outward fan-out of the 38 pads
  under the 0.5 mm minimum track and derived clearance at Stage 3/5.

## 7. Traceability
- Architectural invariants derived from this TS are materialized in
  `spec/invariants.yaml` at Stage 1 after the operator approves the TS; each
  invariant cites a clause below.
- Invariant candidates:
  - §2.2 — STEP_EN pulled to `+3V3` through a 10 kΩ resistor; TMC2209 socket
    STEP/DIR/EN to GPIO25/26/27; no 24 V net on logic pins (`net_isolation`).
  - §2.3, §2.4 — valve/stirrer gate pull-down resistors to `GND`; J3/J4 pin
    nets; `+24V` only on valve/TMC2209/buck nets, never on 3.3 V logic.
  - §2.5 — J5 4-pin pin nets (`+3V3`, `GND`, `LIMIT_EMPTY`, `LIMIT_FULL`);
    EMPTY/FULL pull-ups to `+3V3`; NPN OC sensors on GPIO35/GPIO32.
  - §2.6 — J7 pin nets; DS18B20 pull-up to `+3V3`.
  - §2.7 — J10 pin membership and order matching `ph_orp_ise` J1; SDA/SCL on
    GPIO18/19; no I2C pull-ups on the controller board.
  - §2.8 — U2RXD pull-up to `+3V3`; U2TXD series resistor; J9 pin nets; no
    pull on GPIO3.
  - §3.3, §3.4 — LED connector on `+3V3` not a GPIO; series fuse/clamp components on
    the 3.3 V rail (verified on the bench and by `component_on_net` where a
    net-level invariant applies).
  - §3.6 — connector pinouts fixed at Stage 3 and verified by net
    membership invariants.
- Clause-to-decision map: §1-req `REQ-001..REQ-016`; §2.1 `REQ-003`,
  `REQ-018`; §2.2 `REQ-004`; §2.3 `REQ-007`; §2.4 `REQ-008`; §2.5
  `hardware.md` §3.3; §2.6 `hardware.md` §3.4; §2.7 `REQ-016`; §2.8
  `REQ-005`; §2.9/§3.1–3.3 `REQ-009..REQ-011`, `REQ-019`; §4 `REQ-012`–
  `REQ-014`; §5 `REQ-017`.
