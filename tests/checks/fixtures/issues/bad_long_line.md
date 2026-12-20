---
type: Known Issue
title: Gate misses a staged issue document
description: Staged issue documents bypass the gate because the selector misses docs/issues.
tags: [gates, issues]
timestamp: 2026-12-20
status: open
created: 2026-12-20
severity: medium
affected_component: gates
---

# Gate misses a staged issue document

## Problem
This problem line is intentionally longer than the one hundred and twenty character cap so that the width rule fails the issue check as designed.

## Root Cause
The gate has no selector for issue documents.

## Solution
Add a staged issue selector and run the issue linter on it.

## Edge Cases
An empty issue directory is a no-op.

## References
- docs/code_style.md

## Verification
Pre-implementation: reproduced in a scratch repository.

## Validation
Post-implementation: not yet validated.
