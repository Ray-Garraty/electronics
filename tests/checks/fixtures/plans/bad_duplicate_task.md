# Sample Plan

## Overview
This fixture reuses one task id twice so the uniqueness rule fires.

## Tasks
- [ ] TASK-1: Write the check module
      DEPENDS ON: none
      PRECONDITIONS: none
      ACTIONS: create scripts/checks/plans.py
      DONE WHEN: the module exists and imports cleanly
      AFFECTS: scripts/checks/plans.py
- [ ] TASK-1: Write the module again
      DEPENDS ON: none
      PRECONDITIONS: none
      ACTIONS: repeat the first card
      DONE WHEN: the duplicate is caught
      AFFECTS: scripts/checks/plans.py

## Acceptance
The ids are unique.

## Progress
status: in_progress
current_task: TASK-1
last_updated: 2026-12-13
