# Decision log

Each approval records the date, actor, rationale and the hash of the approved
artifact. Human gates remain human decisions.

## G1 approval

Record the human approval as a fenced `yaml` block with `gate: G1`,
`approved: true`, `date`, `actor`, `rationale`, `invariants_sha256` and
`invariants_md_sha256`. `pcb invariants render` prints both hashes after writing
`spec/invariants.md`; approve only after reviewing that rendering.

