# Sample Plan

## Overview
This fixture has a task card that depends on a later task card, which is forbidden.

## Tasks
- [ ] TASK-1: Write the check module
      DEPENDS ON: none
      PRECONDITIONS: TASK-2 done
      ACTIONS: create scripts/checks/plans.py and wait for TASK-2
      DONE WHEN: the module exists and as recorded in TASK-2 evidence imports cleanly
      AFFECTS: scripts/checks/plans.py
- [ ] TASK-2: Wire the check into the gate
      DEPENDS ON: none
      PRECONDITIONS: TASK-1 done
      ACTIONS: call the module from gate.py
      DONE WHEN: the gate invokes PLN-001..PLN-010
      AFFECTS: scripts/checks/gate.py

## Progress
status: in_progress
current_task: TASK-1
last_updated: 2026-12-13
