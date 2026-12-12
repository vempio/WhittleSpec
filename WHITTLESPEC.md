## Verification
Binding: make ws-test
Results: build/out/junit/*.xml

Runs every suite under `build/*.test.sh` plus both validators; the Python suites also write JUnit results. Both layer-validator classes —
marker and inventory integrity, and unmarked environment mechanisms — are hard gates at zero.
Individual suites can be run directly mid-task; the aggregate is what a completion gate requires.

## Work ledger
Binding: local

## Durability
Binding: git commit; timing: per-task

## Discovery capture
Binding: ratified invariants -> context/constraints.md (each with a violation test and an audit status); otherwise the defaults

## Evidence profile
Binding: automated check plus a demo; a check alone is never sufficient

## Diagram viewer
Binding: flow

Flow with status colouring (https://github.com/vempio/flow), reached through its `create_diagram` / `update_diagram`
tools; the status for a diagram goes to `.flow/status/<diagram id>.json`.
