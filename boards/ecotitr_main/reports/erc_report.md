# ERC report

ERC is run by `pcb erc` (`kicad-cli sch erc`, all severities).
- erc_errors: 0
- erc_warnings: 178
- erc_warning_types: 2

## ERC justifications

- footprint_link_issues: Footprints are named `local:*` and fixed by the catalog variant (G-Lib); no external `local` footprint library table is loaded during schematic ERC. Package manufacturability is checked by G2 and footprint parity by G-Parity.
- lib_symbol_issues: Every placed symbol is an embedded snapshot in the schematic's lib_symbols block (README section 6.8); the design deliberately has no external `local` symbol library table, so KiCad reports the `local:` prefix as an unconfigured library. The netlist and G-Lib use the embedded definitions, not an external library.
