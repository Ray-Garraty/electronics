---
type: Known Issue
title: Stale probe-guard alerts replay in a modal on GUI startup
description: >
  A fresh GUI shows historical PROBE_EVENT probe-guard alerts from the journal
  even though the Z probe state is "—" and the probes are disconnected.
tags: [cnc_sender, gui, modal, alerts, probe_guard, state]
timestamp: 2027-01-01
status: open
created: 2027-01-01
severity: medium
affected_component: tools/cnc_sender
---

# Stale probe-guard alerts replay in a modal on GUI startup

## Problem

After the GUI was started on 2027-01-01, the live window (PID 77907, HEAD `59375c1`,
python module `tools.cnc_sender.gui`) showed the modal "Сообщение" with two identical
blocks of text:

```
PROBE_EVENT axis=Z dir=-1 state=stopped
PROBE_EVENT axis=Z dir=-1 state=stopped
```

Provenance: window `0x4e0001a` ("Сообщение", 400x440, `_NET_WM_PID = 77907`), captured
by `.opencode/skills/cnc-sender-gui/scripts/observe_gui.sh`; the xwd capture was
converted to `/tmp/opencode/current-window.png`. The GUI log
`/tmp/opencode/pcb-sender-gui.log` was empty. The operator states that the Z probes
are completely disabled now, and the status panel "Z щуп" shows "—". The journal
projection at seq 17844 confirms `probe_triggered = False` and `pins = frozenset()`.

The journal tail after the fresh session start (seq 17831-17844, verbatim, wrapped for
the 120-column limit) contains no `probe_guard` and no `alert` events:

```
{"actor":"sender","corr_id":null,"payload":{"limits_sha256":"bb62f32f1adc05816907dbd2ebecde40",
"port":"/dev/ttyUSB0","probing_sha256":"de73823d832d90986ff79d5f0417b0d47efddaf74e099f78035a5e04c2f1ece9",
"profiles":{"limits":"bb62f32f1adc05816907dbd2ebecde40d22bfc4d7f082e2a87711578e2da64c0",
"probing":"de73823d832d90986ff79d5f0417b0d47efddaf74e099f78035a5e04c2f1ece9",
"serial":"1c97d59bfb37aa96e5dac72db41a5413979971d3b0bde6b440093b29d42e09b1"},
"schema_version":1,"seq":17831,"subsystem":"session",
"ts":"2027-01-01T05:36:18.304+00:00","type":"session_start"}
{"actor":"sender","corr_id":"c5","payload":{"line":"?","response":
["<Alarm|MPos:0.000,0.000,0.000|WCO:-114.363,-62.173,-30.730>"]},"schema_version":1,
"seq":17841,"subsystem":"baseline","ts":"2027-01-01T05:36:18.398+00:00","type":"ack"}
{"actor":"gui","corr_id":"c7","payload":{"bytes":3,"line":"$X",
"reason":"preflight_alarm_clear"},"schema_version":1,"seq":17842,"subsystem":"preflight",
"ts":"2027-01-01T05:36:19.312+00:00","type":"line_sent"}
{"actor":"gui","corr_id":"c7","payload":{"line":"$X",
"response":["[MSG:Caution: Unlocked]","ok"]},"schema_version":1,"seq":17843,
"subsystem":"preflight","ts":"2027-01-01T05:36:19.318+00:00","type":"ack"}
```

The probe-guard text in the modal is historical. The last `probe_guard`/`alert` pairs
in the journal are seq 17729-17732 from 05:21:43-05:21:44 (verbatim, wrapped):

```
{"actor":"gui","corr_id":null,"payload":{"axis":"Z","direction":-1,"pins":["P"],
"position":[-114.362,-62.172,-29.96],"raw":"PROBE_EVENT axis=Z dir=-1 state=stopped",
"source":"firmware","state":"stopped"},"schema_version":1,"seq":17729,
"subsystem":"probe","ts":"2027-01-01T05:21:43.580+00:00","type":"probe_guard"}
{"actor":"gui","corr_id":null,"payload":{"source":"firmware",
"text":"PROBE_EVENT axis=Z dir=-1 state=stopped"},"schema_version":1,"seq":17730,
"subsystem":"session","ts":"2027-01-01T05:21:43.581+00:00","type":"alert"}
{"actor":"gui","corr_id":null,"payload":{"axis":"Z","direction":-1,"pins":["P"],
"position":[-114.362,-62.172,-29.96],"raw":"PROBE_EVENT axis=Z dir=-1 state=stopped",
"source":"firmware","state":"stopped"},"schema_version":1,"seq":17731,
"subsystem":"probe","ts":"2027-01-01T05:21:44.006+00:00","type":"probe_guard"}
{"actor":"gui","corr_id":null,"payload":{"source":"firmware",
"text":"PROBE_EVENT axis=Z dir=-1 state=stopped"},"schema_version":1,"seq":17732,
"subsystem":"session","ts":"2027-01-01T05:21:44.006+00:00","type":"alert"}
```

Impact: a freshly started GUI falsely warns about a probe-guard stop while the Z probe
is physically/logically off ("Z щуп" = "—"), and blocks the window with OK until the
operator dismisses stale history. The operator cannot distinguish it from a live probe
event.

## Root Cause

`MainWindow._last_firmware_alert_seq` starts at `0` on every new window
(`tools/cnc_sender/gui/window.py:126`). `_apply_firmware_alerts(state)`
(`window.py:701-706`) walks all `state.alerts` and emits every firmware alert whose seq
is greater than that cursor. The machine state is projected from the append-only journal,
so `state.alerts` contains historical firmware alerts from earlier sessions; the current
projection has 18 alerts, including four firmware alerts at seq 17682, 17684, 17730 and
17732.

On startup the first status update therefore replays all historical firmware alerts
through `alert_received`/`_show_alert`, merging the duplicate `PROBE_EVENT` texts into
the modal. The live probe state is a separate field: `state.probe_triggered` is `False`
in the same projection, so `status_panel.update_state` sets "Z щуп" to "—"
(`tools/cnc_sender/gui/status_panel.py:139-144`). No `probe_guard` event exists after
`session_start` seq 17831.

## Solution

Proposed direction (implementation pending; report stays `open`):

- Treat only firmware alerts produced after the current session start as live alerts:
  initialize the cursor from the historical projection (maximum existing firmware alert
  seq) or from the `session_start` event's seq, instead of `0`.
- Keep emitting every newly generated firmware alert once, including live probe-guard
  alerts and their duplicate-frame merging; keep the probe-guard fail-closed behavior
  unchanged.
- Add a regression test first (recorded red): construct a new window and deliver a
  status whose projected `alerts` contain old firmware probe-guard alerts -> no modal and
  no `alert_received`; then deliver a newer alert -> exactly one modal.
- Options rejected: deleting/clearing the journal (loses audit history), suppressing
  only `PROBE_EVENT` text (would hide real live probe-guard alerts), or tying alert
  display to `state.probe_triggered` (old alerts would still fire while the probe is
  active for other reasons).

## Edge Cases

- Fresh GUI with a journal containing old firmware alerts but no active probe: must show
  no modal.
- A live firmware probe-guard alert after startup: must still show exactly one modal
  even when firmware sends it twice within the debounce window.
- Multiple old alerts of different texts (for example old probe guard and old other
  firmware messages): none should replay on startup.
- Reconnect after a session gap: the new session's cursor must not re-display alerts
  that predate its own `session_start`.
- Historical file alerts (`source = "file"`) and current probe status "—" stay
  independent of the firmware alert cursor.

## References

- [tools/cnc_sender/gui/window.py](../../tools/cnc_sender/gui/window.py)
  (`_last_firmware_alert_seq`, `_apply_firmware_alerts`, `_show_alert`, `_post_alert`)
- [tools/cnc_sender/gui/status_panel.py](../../tools/cnc_sender/gui/status_panel.py)
  (`update_state`, "Z щуп" / `state.probe_triggered`)
- [tools/cnc_sender/state.py](../../tools/cnc_sender/state.py) (`project_events`,
  `_on_alert`, `MachineState.alerts`)
- [tools/cnc_sender/events.py](../../tools/cnc_sender/events.py) (`read_events`)
- [docs/issues/archive/27_01_01_cannot_raise_z_after_jog_probe_guard.md]
  (archive/27_01_01_cannot_raise_z_after_jog_probe_guard.md) (earlier probe-guard event
  recording context)
- Journal: `~/.local/state/pcb-sender/journal.jsonl` (external, seq 17729-17732,
  17831-17844)
- Screenshot: `/tmp/opencode/current-window.png` (live capture, PID 77907)

## Verification

Pre-implementation analysis (fix and red regression test not authored yet):

1. Live modal evidence: `observe_gui.sh` selected window `0x4e0001a` "Сообщение"
   (`_NET_WM_PID = 77907`); `/tmp/opencode/current-window.png` shows two identical
   `PROBE_EVENT axis=Z dir=-1 state=stopped` blocks and the OK button.
2. Current journal projection at seq 17844 (`.venv/bin/python` using
   `read_events`/`project_events`) -> `events 17844`, `probe_triggered False`,
   `pins frozenset()`, `alerts_total 18`; firmware alerts are exactly seq 17682, 17684,
   17730, 17732 (all `PROBE_EVENT axis=Z dir=-1 state=stopped`).
3. Latest session excerpt: seq 17831 `session_start` through seq 17844 `preflight` has no
   `probe_guard` or `alert` event; the last such events are seq 17729-17732 at 05:21.
4. Code path: `_last_firmware_alert_seq` initialized to `0`; `_apply_firmware_alerts`
   emits all projected firmware alerts because project_events folds the whole journal
   into `state.alerts`.
5. Operator observation: "Z щупы сейчас вообще отключены" and status panel "Z щуп" is
   "—"; matches `probe_triggered = False` in the projection.
6. Red regression test: not yet written; it will be authored before the fix.

## Validation

Not yet validated: the fix is not implemented. Post-fix validation must start a fresh
GUI against a journal containing old firmware probe-guard alerts and confirm no modal /
`alert_received` on startup, confirm the status panel still shows "—" with probes off,
then trigger a new firmware alert and confirm exactly one merged modal appears. Record
the live journal excerpt and test output here; no PASS is claimed.
