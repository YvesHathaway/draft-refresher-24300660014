---
name: resume
description: Reconcile durable state and safely resume an unfinished ABS draft-refresh run with a local Word worker.
type: prompt
whenToUse: When the user resumes an interrupted refresh or opens an existing project.
---

# Resume a dr run

1. Call `POST /runs/{run_id}/reconcile` before dispatching new work.
2. Verify the package version, source and target hashes, worker fencing token, artifact hashes, and pending submissions.
3. Classify work as verified, pending, running, missing, or inconsistent. Quarantine late or inconsistent results. A saved idempotency receipt whose artifact is missing requires recovery rather than a success claim.
4. Restart the portable worker with `controller/dr.py worker RUN_ID --open` on macOS or Windows after reconciliation passes. The worker reuses a verified artifact with the same SHA-256 instead of registering a duplicate.
5. If a source changed, require selective-rebase approval from an authorized deal-team member. Resume only after reconciliation passes and report the result in Chinese.
