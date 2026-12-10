# Requirement Traceability

Reference material for linking tests to acceptance criteria when SDD context is available. The summary lives in `SKILL.md`; this file has the full procedure.

## AC References in Test Comments

Cite the criterion a test covers in its Goal comment as `AC: <spec> AC-n` — the spec's directory name and the criterion's number from `requirements.md` / `umbrella-requirements.md` — with a brief summary so the reader doesn't have to look it up:

```python
# Goal: Verify fail-fast on missing file (AC: order-import AC-3, immediate clear failure)
```

The spec's name keeps citations unambiguous when tests serve several specs, and keeps them valid after a spec moves to `specs/_completed/`. A test covering several criteria names them together: `AC: order-import AC-1, AC-3`. A single criterion may need multiple tests. The summary is a few words, not a copy of the full AC. Citations are the only link from a test to a criterion: old forms without the spec's name, such as a bare `R-3` or `(AC 2)`, are not counted; `/ws.refine` rewrites them when it brings a spec with finished work under traceability. Many tests (edge cases, invariants) won't trace to any AC -- that's normal and expected.

## Coverage Reporting

The report comes from `ws-trace.py` in the `ws._meta` skill directory (the sibling rule), run from the project root as `python3 …/ws-trace.py specs/<spec>`. It prints each criterion with its citing tests as JSON; a citation on a test still marked todo or skip counts as pending, not as coverage. Without Python, read the citations yourself and say that you did.

At two points in the cycle, report coverage status:

1. **After `/ws.tdd.idea`**: "X of Y acceptance criteria have test ideas. Uncovered: [list]." This catches missing coverage before any implementation.
2. **After each `/ws.tdd.red` batch**: "X of Y acceptance criteria now have executable tests. Still in outline/idea only: [list]. Uncovered: [list]." This tracks progress as tests become real.

## Without SDD Context

When TDD skills are used standalone (no `requirements.md` / `umbrella-requirements.md`), skip AC references and coverage reporting. Tests are still valuable without formal traceability -- the convention is additive, not required.
