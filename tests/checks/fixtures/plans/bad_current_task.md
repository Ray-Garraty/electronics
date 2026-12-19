# Sample Plan

## Overview
This fixture points current_task at the wrong card so the dereliction rule fires.

## Tasks
- [ ] TASK-1: Write the check module
      DEPENDS ON: none
      PRECONDITIONS: none
      ACTIONS: create scripts/checks/plans.py
      DONE WHEN: the module exists and imports cleanly
      AFFECTS: scripts/checks/plans.py
- [x] TASK-2: Wire the check into the gate
      DEPENDS ON: TASK-1
      PRECONDITIONS: TASK-1 done
      ACTIONS: call the module from gate.py
      DONE WHEN: the gate invokes PLN-001..PLN-008
      AFFECTS: scripts/checks/gate.py

## Acceptance
Both cards are complete.

## Progress
status: in_progress
current_task: TASK-2
last_updated: 2026-12-13
