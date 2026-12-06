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

The analog and digital grounds meet at a single tie point under U1.

## 1.7 Simulation targets

The quiescent output is half the reference divider. The low-frequency gain stays
within the passband target. The settled output remains inside the ADC input range.
