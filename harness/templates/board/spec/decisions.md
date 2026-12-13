# Decision log

Each approval records the date, actor, rationale and the hash of the approved
artifact. Human gates remain human decisions.

## G1 approval

Record the human approval as a fenced `yaml` block with `gate: G1`,
`approved: true`, `date`, `actor`, `rationale`, `invariants_sha256` and
`invariants_md_sha256`. `pcb invariants render` prints both hashes after writing
`spec/invariants.md`; approve only after reviewing that rendering.

## G8 approval

After a successful mill and assembly, run `pcb handoff` and record a fenced `yaml`
block with `gate: G8`, `approved: true`, `date`, `actor`, `rationale`,
`board_sha256`, `constraints_sha256`, `isolation_sha256`, `drill_<size>_sha256`
(one per drill bit file, e.g. `drill_0p4_sha256`), `outline_sha256` and
`runbook_sha256`. The command prints the expected hashes on the first run, before
the approval exists.

