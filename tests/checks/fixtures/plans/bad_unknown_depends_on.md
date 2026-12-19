# Sample Plan

## Overview
This fixture declares a dependency on a TASK id that does not exist in the plan.

## Tasks
- [ ] TASK-1: Write the check module
      DEPENDS ON: TASK-9
      PRECONDITIONS: none
      ACTIONS: create scripts/checks/plans.py
      DONE WHEN: the module exists and imports cleanly
      AFFECTS: scripts/checks/plans.py

## Acceptance
The module exists.

## Progress
status: in_progress
current_task: TASK-1
last_updated: 2026-12-13
