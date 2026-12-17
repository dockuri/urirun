# Ticket 004: Plan one declared read operation in host ask through ApiFit

- **ID**: ticket-004
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-17

## Goal and scope

Task PLF-016 (R05) of the ApiFit rollout: map declared read routes and their
arguments to the existing URI flow in `host ask`, as an explicit planner.

SESSION_EXECUTION_AUTHORIZATION: User asked to take the rollout tasks one after another.

## Acceptance criteria

- [x] AC-01: host ask --planner apifit turns a prompt into one ordinary URI step for an admitted concrete read route; unknown identifiers, negated requests and invalid arguments are refused.
- [x] AC-02: The default planner, --no-llm, the dry-run default and the separate --execute decision are kept; an undeclared execution flag in a payload is refused.
- [x] AC-03: Old and new plans are compared on the same Polish and English fixtures with p50 and p95, without contacting nodes.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

## Evidence

Seven read routes; 14 read requests and 6 that must be refused, in Polish and
English. Planning only; the single connection is to the local model.

| Planner | Exact plan or correct refusal | Wrong plans | p50 | p95 |
| --- | --- | --- | --- | --- |
| `--no-llm` (existing heuristic), 30 rounds | 180 of 600 | 120 of 600 | 0.2 ms | 1.1 ms |
| `--planner apifit` with d1:2b, 3 rounds | 60 of 60 | 0 of 60 | 2332 ms | 5027 ms |

"Exact" means one step for the requested route. The heuristic also adds a health
step to some otherwise right plans; those count as not exact, not as wrong.
The existing provider-backed planner was not measured. The host was loaded.
