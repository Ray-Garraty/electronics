# ERC report

ERC is run by `pcb erc` (`kicad-cli sch erc`, all severities). Two warning
types remain and are justified here; every other type is absent.

- lib_symbol_issues: every placed symbol is an embedded snapshot in the
  schematic's `lib_symbols` block (README section 6.8); the design deliberately
  has no external `local` symbol library table, so KiCad reports the `local:`
  prefix as an unconfigured library. The netlist and G-Lib use the embedded
  definitions, not an external library.
- footprint_link_issues: footprints are named `local:*` and fixed by the
  catalog variant (G-Lib); no external `local` footprint library table is
  loaded during schematic ERC. Package manufacturability is checked by G2 and
  footprint parity by G-Parity.
- endpoint_off_grid: the schematic is generated from the netlist on a 0.01 mm placement grid; this ERC warning is cosmetic, and the wire-connectivity gate verifies that every component pin is actually joined by a wire.
