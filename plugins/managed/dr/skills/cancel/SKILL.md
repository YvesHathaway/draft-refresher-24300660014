---
name: cancel
description: Cancel a refresh while fencing workers and preserving all state and evidence.
type: prompt
whenToUse: When the user explicitly asks to stop a run permanently.
---

# Cancel a dr run

Require explicit user confirmation. Call `POST /runs/{run_id}/cancel` with the actor and reason. The controller stops new dispatches, fences active workers, records `CANCELLED`, and preserves state and evidence. Cancellation is terminal and is never auto-resumed.
