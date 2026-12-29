---
name: status
description: Inspect authoritative run, branch, issue, artifact, local worker, and export status in Chinese.
type: prompt
whenToUse: When the user asks for refresh progress, Word output, or export eligibility.
---

# Inspect dr status

Read `GET /runs/{run_id}` and present the authoritative state in Chinese: run status, current stages, branch states, open issues, artifact versions, worker lease, package version, and export eligibility. Never infer completion from generated files or assistant messages.

For verified Word output, read `GET /runs/{run_id}/artifacts`, confirm `state=VERIFIED`, verify the local file and SHA-256, then run `controller/dr.py open ARTIFACT_PATH` when the user asks to display it. Report `display_error` separately from document execution status. Do not mark a run export-eligible merely because a DOCX opens.
