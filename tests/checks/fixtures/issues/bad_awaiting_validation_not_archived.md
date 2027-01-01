---
type: Known Issue
title: Gate misses a staged issue document
description: Staged issue documents bypass the gate because the selector misses docs/issues.
tags: [gates, issues]
timestamp: 2026-12-20
status: awaiting_validation
created: 2026-12-20
severity: medium
affected_component: gates
---

# Gate misses a staged issue document

## Problem
A staged issue document is not passed to the issue linter, so malformed reports commit
without a finding.

## Root Cause
The gate classifies plan documents but has no selector for issue documents.

## Solution
Add a staged issue selector and run the issue linter on it.

## Edge Cases
An empty issue directory is a no-op; archived issues are checked only when staged.

## References
- docs/code_style.md

## Verification
Pre-implementation: staged a malformed issue in a scratch repository and the gate
returned PASS.

## Validation
Post-implementation: not yet validated; status remains open.
