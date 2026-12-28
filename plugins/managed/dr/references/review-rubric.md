# dr review rubric

## Finding severity

- `BLOCKING`: accuracy, evidence, legal/compliance, native-revision, or export-integrity failure. Prevents approval and final export.
- `MAJOR`: material inconsistency, missing dependency, unsupported narrative, or significant fidelity issue. Prevents approval until resolved.
- `MINOR`: editorial or presentation issue that does not affect accuracy. Must be logged and disclosed for reviewer consideration.

## Verdicts

- `REVISE`: any open BLOCKING or MAJOR finding, missing mandatory critic, or failed deterministic gate.
- `ACCEPT`: all mandatory critics covered and no open BLOCKING/MAJOR finding on the exact candidate.

Every finding includes run ID, candidate ID, critic, severity, evidence paths, target locations, and repair instruction. A resolved finding closes only after recalculation and fresh review.
