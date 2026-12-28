from __future__ import annotations

from .domain import Approval, DomainError, RunCreate, RunStage, RunStatus, new_id
from .store import Store


class Orchestrator:
    def __init__(self, store: Store):
        self.store = store

    def start(self, request: RunCreate, actor: str = "system") -> dict:
        run = self.store.create_run(request)
        return self.store.transition(
            run["run_id"], 0, actor, f"start:{run['run_id']}",
            status=RunStatus.ACTIVE,
        )

    def new_candidate(self, run_id: str) -> dict:
        run = self.store.get_run(run_id)
        try:
            return self.store.create_candidate(run_id, run["state_revision"], f"candidate:{run_id}:{new_id()}")
        except DomainError:
            if run["attempts"] >= run["max_attempts"] or run["review_round"] >= run["max_rounds"]:
                self.store.transition(
                    run_id, run["state_revision"], "orchestrator", f"exhausted:{run_id}:{new_id()}",
                    status=RunStatus.EXHAUSTED,
                )
            raise

    def seal_round(self, run_id: str) -> dict:
        result = self.store.seal_critic_round(run_id)
        run = self.store.get_run(run_id)
        if result["verdict"] == "REVISE":
            if run["review_round"] >= run["max_rounds"]:
                return self.store.transition(
                    run_id, run["state_revision"], "orchestrator", f"exhausted:{run_id}:{new_id()}",
                    status=RunStatus.EXHAUSTED,
                )
            self.store.transition(
                run_id, run["state_revision"], "orchestrator", f"repair:{run_id}:{new_id()}",
                stage=RunStage.REPAIR,
            )
        return result

    def ready_for_approval(self, run_id: str, actor: str = "orchestrator") -> dict:
        run = self.store.get_run(run_id)
        return self.store.transition(
            run_id, run["state_revision"], actor, f"ready:{run_id}:{new_id()}",
            status=RunStatus.READY_FOR_APPROVAL, stage=RunStage.APPROVE,
        )

    def complete(self, run_id: str, approval: Approval) -> dict:
        run = self.store.get_run(run_id)
        return self.store.complete(run_id, run["state_revision"], approval, f"complete:{run_id}:{new_id()}")

    def pause(self, run_id: str, actor: str) -> dict:
        run = self.store.get_run(run_id)
        return self.store.transition(
            run_id, run["state_revision"], actor, f"pause:{run_id}:{new_id()}",
            status=RunStatus.PAUSED,
        )

    def resume(self, run_id: str, actor: str = "system") -> dict:
        run = self.store.get_run(run_id)
        return self.store.transition(
            run_id, run["state_revision"], actor, f"resume:{run_id}:{new_id()}",
            status=RunStatus.ACTIVE,
        )
