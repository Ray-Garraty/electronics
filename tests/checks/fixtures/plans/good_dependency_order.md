# Sample Plan

## Overview
This fixture records backward dependencies, reverse notes and BLOCKS, all allowed.

## Tasks
- [ ] TASK-1: Write the check module
      DEPENDS ON: none
      PRECONDITIONS: none; TASK-2 depends on this card
      ACTIONS: create scripts/checks/plans.py before TASK-2
      DONE WHEN: the module exists and imports cleanly
      BLOCKS: TASK-2
      AFFECTS: scripts/checks/plans.py
      SPEC IMPACT: none; findings feed TASK-2
- [ ] TASK-2: Wire the check into the gate
      DEPENDS ON: TASK-1
      PRECONDITIONS: TASK-1 done
      ACTIONS: call the module from gate.py
      DONE WHEN: the gate invokes PLN-001..PLN-010
      AFFECTS: scripts/checks/gate.py

## Progress
status: in_progress
current_task: TASK-1
last_updated: 2026-12-13
