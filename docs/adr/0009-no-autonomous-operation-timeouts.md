# ADR 0009 — No autonomous timeouts for machine operations

- Status: Accepted (operator signature 2026-12-19)
- Date: 2026-12-19
- Scope: machine-operation paths in `tools/cnc_sender/` (`session.py`, `probe.py`,
  `motion.py`, `job.py` and any future module that waits on a CNC3020 operation)
- Related: `README.md` §2; `AGENTS.md` (No silent assumptions); `docs/code_style.md`
  §4.3, §6.3, §10, §13; `docs/adr/0007_diagnostics_first_sender.md`;
  `docs/plans/archive/006_cnc_sender_manual_motion.md`.

This ADR owns the timeout policy for machine operations. The commit-gate rule and
the sender profiles consume this policy; they do not restate its rationale.

## Context

The sender core currently bounds machine operations with agent-chosen defaults that
no operator named:

- `Session` defaults every command response wait to 2.0 s (`session.py`), so the
  `G38.2` Z-probe move can fail with a transport timeout while the machine is still
  moving.
- `motion.py` adds 10 s status waits, 60 s homing, 60 s raise-Z and a computed
  travel timeout; `job.py` adds a 30 s `M0` hold timeout.
- `README.md` §2 already requires agent-independent timeout values for long-running
  physical operations, but states it only as prose and has no checker.

The operator decisions are: the Z-probe operation waits without a timeout; the 60 s
homing timeout is removed; only machine-operation timeouts are cleaned; the
existing subprocess tool-invocation timeouts in the harness are outside this
decision and keep their current operator-approved values.

## Decision

1. **No autonomous machine-operation timeouts.** A machine operation MUST NOT be
   bounded by a timeout value chosen by the agent "just in case". In the scoped
   modules, a wait ends only on a terminal protocol event (`ok`, `error:`, `ALARM:`,
   a status report), a limit event, a transport error, or an explicit operator
   decision.
2. **No numeric timeout literals or defaults in machine-operation code.** A
   timeout value may enter only from operator-approved profile data or an explicit
   operator argument; `None` means wait without a timeout. Defaults such as
   `timeout: float = 2.0`, `TIMEOUT_SECONDS = 60` and `timeout=30` are violations.
3. **Exception: profile data.** A value that already lives in an operator-approved
   profile (for example probing depth/feed or machine limits) is data, not an
   autonomous timeout; such a value may bound a move only if the operator put it in
   the profile for that purpose.
4. **Cleanup applied now.** Remove the session default/per-command timeout, the
   hold timeout, the motion wait/jog/homing/raise-Z timeouts, and the reset-drain
   timeout in the scoped modules; operations wait without a timeout. The Z probe in
   particular waits for `[PRB:]`/`error:`/`ALARM:` without a timeout.
5. **Excluded paths.** The GUI worker-thread join/stop waits, serial port read
   polling intervals and harness/scripts subprocess tool-invocation timeouts are
   not machine-operation timeouts; this ADR does not change them.
6. **Enforcement.** A new custom commit-gate rule `PROC-002` scans staged Python
   files in the scoped machine-operation modules with an AST checker. It fails a
   commit that introduces a numeric timeout literal/default or a numeric deadline
   term, names the rule and the fix, and is wired into the staged-only runner.
   Bad/good fixtures and self-tests cover both directions; the catalog owns the
   rule entry and cost note.

## Consequences

- A disconnected or silent machine can make a sender operation wait indefinitely;
  the operator regains control through the stop/cancel path or the serial link
  error, not through an agent-chosen timer.
- The Z probe and other long moves no longer fail early at 2 s.
- Any future need to bound a machine operation requires an explicit operator
  decision recorded in an ADR or an operator-approved profile value; it cannot be
  added as a code constant.
- The contract rule catches new violations as soon as the offending file is staged,
  while existing non-scoped timeouts remain untouched.
