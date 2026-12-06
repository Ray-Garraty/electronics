# ERC report

Synthetic board used by the harness tests. The schematic embeds its symbol and
footprint snapshots in `lib_symbols`, so KiCad cannot resolve the `local:` library
nickname from a global library table. These warnings do not indicate a connection
or footprint assignment defect.

## Justified warnings

- lib_symbol_issues: Symbols are committed snapshots embedded in `lib_symbols`; the synthetic `local` library is intentionally not installed globally.
- footprint_link_issues: Footprints are committed snapshots; the synthetic `local` footprint library is intentionally not installed globally.
