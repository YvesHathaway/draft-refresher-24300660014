---
name: start
description: Initialize an evidence-driven ABS draft-refresh run with immutable source versions and a bound Word worker.
type: prompt
whenToUse: When the user starts a new ABS document refresh.
---

# Start a dr run

1. Confirm the deal, target document families, reporting period, source files, and local Word worker.
2. Preserve raw inputs and record their SHA-256 hashes before any processing.
3. Bind the run to the active plugin package version and create it through `POST /runs`.
4. Use only reviewed or synthetic fixtures for versioned tests. Real deal documents remain on the workstation.
5. Report the run ID and any initialization errors in Chinese. Do not claim progress from chat text alone; inspect controller state.
