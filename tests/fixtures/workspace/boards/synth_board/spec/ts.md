# Synthetic technical specification

## 1.1 ADC input

AIN0 carries the ADC non-inverting input.

## 1.2 Virtual ground

The virtual ground ties to the BNC shield.

## 1.3 Isolation

The virtual ground is isolated from GND.

## 1.4 High-impedance node

Only R4 and the test header J1 are on the high-impedance input node.

## 1.5 Guard ring

A grounded guard ring encloses the high-impedance node.

## 1.6 Star ground

All ground copper meets at a single tie point under U1.

## 1.7 Simulation targets

The quiescent output is half the reference divider. The low-frequency gain stays
within the passband target. The settled output remains inside the ADC input range.

```yaml parsed-spec
schema_version: 1
board_envelope_mm:
- 80
- 50
simulation:
  testbench: sim/testbench.sp
  metrics:
  - id: SIM-001
    ts_clause: TS §1.7
    statement: Quiescent output sits at half the reference divider
    analysis: dc
    measure: vout_dc
    min: 0.49
    max: 0.51
    unit: V
  - id: SIM-002
    ts_clause: TS §1.7
    statement: Low-frequency gain stays within the passband target
    analysis: ac
    measure: gain_at_100
    min: 0.45
    max: 0.5
    unit: V/V
  - id: SIM-003
    ts_clause: TS §1.7
    statement: Settled output remains within the ADC input range
    analysis: tran
    measure: vout_max
    min: 0.49
    max: 0.51
    unit: V
```
