from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from dr_controller.domain import (
    Approval,
    BranchState,
    CriticReport,
    DomainError,
    IssueSeverity,
    RunCreate,
    RunStage,
    RunStatus,
    WorkerRegistration,
    WorkerResult,
)
from dr_controller.orchestrator import Orchestrator
from dr_controller.recovery import RecoveryService
from dr_controller.store import Store


def package_hash(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if not path.is_file() or any(part in {"__pycache__", ".pytest_cache", "tests"} for part in path.parts):
            continue
        relative = path.relative_to(root).as_posix().encode()
        digest.update(relative)
        digest.update(path.read_bytes())
    return digest.hexdigest()


def require_token(x_dr_token: str | None = Header(default=None)) -> None:
    expected = os.environ.get("DR_API_TOKEN")
    if expected and x_dr_token != expected:
        raise HTTPException(status_code=401, detail="无效的控制器访问令牌")


class TransitionInput(BaseModel):
    expected_revision: int
    actor: str
    idempotency_key: str
    status: RunStatus | None = None
    stage: RunStage | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class BranchInput(BaseModel):
    key: str
    kind: str
    details: dict[str, Any] = Field(default_factory=dict)


class BranchTransitionInput(BaseModel):
    expected_revision: int
    state: BranchState
    stage: RunStage | None = None


class IssueInput(BaseModel):
    severity: IssueSeverity
    title: str
    description: str
    sources: list[str] = Field(default_factory=list)
    dependents: list[str] = Field(default_factory=list)
    candidate_id: str | None = None


class ResolutionInput(BaseModel):
    actor: str
    decision: str
    evidence: str


class VerificationInput(BaseModel):
    accepted: bool
    actor: str = "critic"


class ArtifactInput(BaseModel):
    candidate_id: str
    version: int
    local_reference: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class ArtifactVerificationInput(BaseModel):
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    revision_count: int = Field(ge=0)
    diagnostics: dict[str, Any] = Field(default_factory=dict)


class RebaseInput(BaseModel):
    source_key: str
    actor: str


class CancelInput(BaseModel):
    expected_revision: int
    actor: str
    reason: str
    idempotency_key: str


def create_app(database_url: str | None = None) -> FastAPI:
    url = database_url or os.environ.get("DR_DATABASE_URL", "sqlite+pysqlite:///./.dr/dr.db")
    store = Store(url)
    orchestrator = Orchestrator(store)
    recovery = RecoveryService(store)
    root = Path(__file__).resolve().parents[1]
    version = os.environ.get("DR_PACKAGE_VERSION", "0.1.0")
    content_hash = os.environ.get("DR_PACKAGE_CONTENT_HASH") or package_hash(root)
    store.register_package(version, content_hash)
    app = FastAPI(title="dr controller", version=version)
    app.state.store = store
    app.state.package_version = version

    @app.exception_handler(DomainError)
    async def domain_error_handler(_, exc: DomainError):
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "package_version": version, "package_hash": content_hash}

    @app.post("/runs", dependencies=[Depends(require_token)])
    def create_run(request: RunCreate) -> dict[str, Any]:
        return orchestrator.start(request)

    @app.get("/runs/{run_id}", dependencies=[Depends(require_token)])
    def get_run(run_id: str) -> dict[str, Any]:
        return store.get_run(run_id)

    @app.post("/runs/{run_id}/transition", dependencies=[Depends(require_token)])
    def transition(run_id: str, request: TransitionInput) -> dict[str, Any]:
        return store.transition(run_id, request.expected_revision, request.actor, request.idempotency_key, request.status, request.stage, request.payload)

    @app.post("/runs/{run_id}/candidates", dependencies=[Depends(require_token)])
    def create_candidate(run_id: str) -> dict[str, Any]:
        return orchestrator.new_candidate(run_id)

    @app.post("/runs/{run_id}/branches", dependencies=[Depends(require_token)])
    def add_branch(run_id: str, request: BranchInput) -> dict[str, Any]:
        return store.add_branch(run_id, request.key, request.kind, request.details)

    @app.get("/runs/{run_id}/branches", dependencies=[Depends(require_token)])
    def list_branches(run_id: str) -> list[dict[str, Any]]:
        return store.list_branches(run_id)

    @app.post("/runs/{run_id}/branches/{key}/transition", dependencies=[Depends(require_token)])
    def transition_branch(run_id: str, key: str, request: BranchTransitionInput) -> dict[str, Any]:
        return store.set_branch_state(run_id, key, request.expected_revision, request.state, request.stage)

    @app.post("/runs/{run_id}/issues", dependencies=[Depends(require_token)])
    def raise_issue(run_id: str, request: IssueInput) -> dict[str, Any]:
        return store.raise_issue(run_id, request.severity, request.title, request.description, request.sources, request.dependents, request.candidate_id)

    @app.get("/runs/{run_id}/issues", dependencies=[Depends(require_token)])
    def list_issues(run_id: str) -> list[dict[str, Any]]:
        return store.list_issues(run_id)

    @app.post("/issues/{issue_id}/resolve", dependencies=[Depends(require_token)])
    def resolve_issue(issue_id: str, request: ResolutionInput) -> dict[str, Any]:
        return store.resolve_issue(issue_id, request.actor, request.decision, request.evidence)

    @app.post("/issues/{issue_id}/verify", dependencies=[Depends(require_token)])
    def verify_issue(issue_id: str, request: VerificationInput) -> dict[str, Any]:
        return store.verify_issue(issue_id, request.accepted, request.actor)

    @app.post("/runs/{run_id}/artifacts", dependencies=[Depends(require_token)])
    def add_artifact(run_id: str, request: ArtifactInput) -> dict[str, Any]:
        return store.add_artifact(run_id, request.candidate_id, request.version, request.local_reference, request.sha256)

    @app.get("/runs/{run_id}/artifacts", dependencies=[Depends(require_token)])
    def list_artifacts(run_id: str, candidate_id: str | None = None) -> list[dict[str, Any]]:
        return store.list_artifacts(run_id, candidate_id)

    @app.post("/artifacts/{artifact_id}/verify", dependencies=[Depends(require_token)])
    def verify_artifact(artifact_id: str, request: ArtifactVerificationInput) -> dict[str, Any]:
        return store.verify_artifact(artifact_id, request.sha256, request.revision_count, request.diagnostics)

    @app.post("/artifacts/{artifact_id}/quarantine", dependencies=[Depends(require_token)])
    def quarantine_artifact(artifact_id: str, reason: str) -> dict[str, Any]:
        return store.quarantine_artifact(artifact_id, reason)

    @app.post("/runs/{run_id}/critics", dependencies=[Depends(require_token)])
    def add_critic(run_id: str, report: CriticReport) -> dict[str, Any]:
        if run_id != report.run_id:
            raise DomainError("Critic path and payload run IDs differ")
        return store.add_critic_report(report)

    @app.post("/runs/{run_id}/critics/seal", dependencies=[Depends(require_token)])
    def seal_critics(run_id: str) -> dict[str, Any]:
        return orchestrator.seal_round(run_id)

    @app.post("/runs/{run_id}/ready", dependencies=[Depends(require_token)])
    def ready(run_id: str) -> dict[str, Any]:
        return orchestrator.ready_for_approval(run_id)

    @app.post("/runs/{run_id}/complete", dependencies=[Depends(require_token)])
    def complete(run_id: str, approval: Approval) -> dict[str, Any]:
        return orchestrator.complete(run_id, approval)

    @app.post("/runs/{run_id}/workers/register", dependencies=[Depends(require_token)])
    def register_worker(run_id: str, request: WorkerRegistration) -> dict[str, Any]:
        return store.register_worker(request.worker_id, request.device_name, request.package_version, request.lease_seconds, run_id)

    @app.post("/workers/{worker_id}/heartbeat", dependencies=[Depends(require_token)])
    def heartbeat(worker_id: str, fencing_token: int) -> dict[str, Any]:
        return store.heartbeat_worker(worker_id, fencing_token)

    @app.post("/workers/{worker_id}/poll", dependencies=[Depends(require_token)])
    def poll(worker_id: str, fencing_token: int) -> dict[str, Any] | None:
        return store.poll_submission(worker_id, fencing_token)

    @app.post("/workers/{worker_id}/complete", dependencies=[Depends(require_token)])
    def complete_work(worker_id: str, result: WorkerResult) -> dict[str, Any]:
        return store.complete_submission(worker_id, result.fencing_token, result.idempotency_key, result.success, result.result)

    @app.post("/runs/{run_id}/submissions", dependencies=[Depends(require_token)])
    def assign(run_id: str, candidate_id: str, role: str, idempotency_key: str, payload: dict[str, Any]) -> dict[str, Any]:
        return store.assign_submission(run_id, candidate_id, role, payload, idempotency_key)

    @app.get("/runs/{run_id}/submissions", dependencies=[Depends(require_token)])
    def submissions(run_id: str) -> list[dict[str, Any]]:
        return store.list_submissions(run_id)

    @app.post("/runs/{run_id}/reconcile", dependencies=[Depends(require_token)])
    def reconcile(run_id: str) -> dict[str, Any]:
        return recovery.reconcile(run_id, version)

    @app.post("/runs/{run_id}/rebase", dependencies=[Depends(require_token)])
    def rebase(run_id: str, request: RebaseInput) -> dict[str, Any]:
        return recovery.request_rebase(run_id, request.source_key, request.actor)

    @app.post("/runs/{run_id}/rebase/approval", dependencies=[Depends(require_token)])
    def approve_rebase(run_id: str, approval: Approval) -> dict[str, Any]:
        return recovery.approve_rebase(run_id, approval)

    @app.post("/runs/{run_id}/pause", dependencies=[Depends(require_token)])
    def pause(run_id: str, actor: str) -> dict[str, Any]:
        return orchestrator.pause(run_id, actor)

    @app.post("/runs/{run_id}/resume", dependencies=[Depends(require_token)])
    def resume(run_id: str) -> dict[str, Any]:
        return orchestrator.resume(run_id)

    @app.post("/runs/{run_id}/cancel", dependencies=[Depends(require_token)])
    def cancel(run_id: str, request: CancelInput) -> dict[str, Any]:
        return store.cancel(run_id, request.expected_revision, request.actor, request.reason, request.idempotency_key)

    @app.get("/runs/{run_id}/events", dependencies=[Depends(require_token)])
    def events(run_id: str) -> list[dict[str, Any]]:
        return store.events(run_id)

    return app


app = create_app()
