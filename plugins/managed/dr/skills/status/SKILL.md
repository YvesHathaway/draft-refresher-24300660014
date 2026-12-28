---
name: status
description: Inspect authoritative run, branch, issue, artifact, worker, and export status in Chinese.
type: prompt
whenToUse: When the user asks for refresh progress or export eligibility.
---

# Inspect dr status

Read `GET /runs/{run_id}` and present the authoritative state in Chinese: run status, current stages, branch states, open issues, artifact versions, worker lease, package version, and export eligibility. Never infer completion from generated files or assistant messages.
