# Sample Plan

## Overview
This fixture declares a forward dependency in DEPENDS ON, which is forbidden.

## Tasks
- [ ] TASK-1: Write the check module
      DEPENDS ON: TASK-2
      PRECONDITIONS: none
      ACTIONS: create scripts/checks/plans.py
      DONE WHEN: the module exists and imports cleanly
      AFFECTS: scripts/checks/plans.py
- [ ] TASK-2: Wire the check into the gate
      DEPENDS ON: TASK-1
      PRECONDITIONS: TASK-1 done
      ACTIONS: call the module from gate.py
      DONE WHEN: the gate invokes PLN-001..PLN-011
      AFFECTS: scripts/checks/gate.py

## Progress
status: in_progress
current_task: TASK-1
last_updated: 2026-12-13
