from __future__ import annotations

from contextlib import contextmanager
from datetime import timedelta
from typing import Any, Iterator

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, JSON, String, UniqueConstraint, create_engine, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from .domain import (
    ACCURACY_SEVERITIES,
    REQUIRED_CRITICS,
    Approval,
    ArtifactState,
    BranchState,
    CriticReport,
    DomainError,
    IssueSeverity,
    IssueStatus,
    RunCreate,
    RunStage,
    RunStatus,
    SubmissionStatus,
    ensure_stage_transition,
    ensure_transition,
    new_id,
    utcnow,
)


class Base(DeclarativeBase):
    pass


class PackageRecord(Base):
    __tablename__ = "packages"
    version: Mapped[str] = mapped_column(String, primary_key=True)
    content_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=utcnow)


class RunRecord(Base):
    __tablename__ = "runs"
    run_id: Mapped[str] = mapped_column(String, primary_key=True)
    deal_id: Mapped[str] = mapped_column(String, index=True)
    package_version: Mapped[str] = mapped_column(ForeignKey("packages.version"))
    status: Mapped[str] = mapped_column(String, index=True)
    stage: Mapped[str] = mapped_column(String)
    state_revision: Mapped[int] = mapped_column(Integer, default=0)
    current_candidate_id: Mapped[str | None] = mapped_column(String, nullable=True)
    review_round: Mapped[int] = mapped_column(Integer, default=0)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer)
    max_rounds: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class EventRecord(Base):
    __tablename__ = "events"
    sequence: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String, unique=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.run_id"), index=True)
    state_revision: Mapped[int] = mapped_column(Integer)
    event_type: Mapped[str] = mapped_column(String)
    actor: Mapped[str] = mapped_column(String)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    idempotency_key: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("run_id", "idempotency_key", name="uq_event_idempotency"),)


class BranchRecord(Base):
    __tablename__ = "branches"
    branch_id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.run_id"), index=True)
    key: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)
    stage: Mapped[str] = mapped_column(String, default=RunStage.INGEST.value)
    state: Mapped[str] = mapped_column(String, default=BranchState.ELIGIBLE.value)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    updated_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    __table_args__ = (UniqueConstraint("run_id", "key", name="uq_branch_key"),)


class IssueRecord(Base):
    __tablename__ = "issues"
    issue_id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.run_id"), index=True)
    candidate_id: Mapped[str | None] = mapped_column(String, nullable=True)
    severity: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String, default=IssueStatus.OPEN.value)
    title: Mapped[str] = mapped_column(String)
    description: Mapped[str] = mapped_column(String)
    sources: Mapped[list[str]] = mapped_column(JSON, default=list)
    dependents: Mapped[list[str]] = mapped_column(JSON, default=list)
    resolution: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ArtifactRecord(Base):
    __tablename__ = "artifacts"
    artifact_id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.run_id"), index=True)
    candidate_id: Mapped[str] = mapped_column(String, index=True)
    version: Mapped[int] = mapped_column(Integer)
    local_reference: Mapped[str] = mapped_column(String)
    sha256: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String, default=ArtifactState.PENDING.value)
    word_revision_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    diagnostics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("run_id", "candidate_id", "version", name="uq_artifact_version"),)


class CriticRecord(Base):
    __tablename__ = "critic_reports"
    report_id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.run_id"), index=True)
    candidate_id: Mapped[str] = mapped_column(String, index=True)
    round_no: Mapped[int] = mapped_column(Integer)
    critic: Mapped[str] = mapped_column(String)
    verdict: Mapped[str] = mapped_column(String)
    findings: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    created_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("run_id", "candidate_id", "round_no", "critic", name="uq_critic_round"),)


class ApprovalRecord(Base):
    __tablename__ = "approvals"
    approval_id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.run_id"), index=True)
    kind: Mapped[str] = mapped_column(String)
    actor: Mapped[str] = mapped_column(String)
    decision: Mapped[str] = mapped_column(String)
    evidence: Mapped[str] = mapped_column(String, default="")
    created_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=utcnow)


class WorkerRecord(Base):
    __tablename__ = "workers"
    worker_id: Mapped[str] = mapped_column(String, primary_key=True)
    device_name: Mapped[str] = mapped_column(String)
    package_version: Mapped[str] = mapped_column(ForeignKey("packages.version"))
    run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.run_id"), nullable=True)
    fencing_token: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String, default="IDLE")
    current_submission_id: Mapped[str | None] = mapped_column(String, nullable=True)
    expires_at: Mapped[Any | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_seconds: Mapped[int] = mapped_column(Integer, default=60)


class SubmissionRecord(Base):
    __tablename__ = "submissions"
    submission_id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.run_id"), index=True)
    candidate_id: Mapped[str] = mapped_column(String, index=True)
    idempotency_key: Mapped[str] = mapped_column(String, unique=True)
    role: Mapped[str] = mapped_column(String)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String, default=SubmissionStatus.PENDING.value)
    worker_id: Mapped[str | None] = mapped_column(String, nullable=True)
    fencing_token: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=utcnow)
    processed_at: Mapped[Any | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SourceVersionRecord(Base):
    __tablename__ = "source_versions"
    source_version_id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    deal_id: Mapped[str] = mapped_column(String, index=True)
    document_type: Mapped[str] = mapped_column(String)
    entity: Mapped[str] = mapped_column(String)
    scope: Mapped[str] = mapped_column(String)
    period: Mapped[str] = mapped_column(String)
    unit: Mapped[str] = mapped_column(String)
    audit_status: Mapped[str] = mapped_column(String)
    local_reference: Mapped[str] = mapped_column(String)
    sha256: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer)
    ingested_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("deal_id", "local_reference", "sha256", name="uq_source_content"),)


class FactRecord(Base):
    __tablename__ = "facts"
    fact_id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    deal_id: Mapped[str] = mapped_column(String, index=True)
    metric: Mapped[str] = mapped_column(String)
    entity: Mapped[str] = mapped_column(String)
    scope: Mapped[str] = mapped_column(String)
    period: Mapped[str] = mapped_column(String)
    period_kind: Mapped[str] = mapped_column(String)


class FactVersionRecord(Base):
    __tablename__ = "fact_versions"
    fact_version_id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    fact_id: Mapped[str] = mapped_column(ForeignKey("facts.fact_id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    value: Mapped[str] = mapped_column(String)
    unit: Mapped[str] = mapped_column(String)
    source_version_id: Mapped[str] = mapped_column(ForeignKey("source_versions.source_version_id"))
    source_location: Mapped[str] = mapped_column(String)
    approved: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("fact_id", "version", name="uq_fact_version"),)


class AliasRecord(Base):
    __tablename__ = "alias_mappings"
    alias_id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    left_metric: Mapped[str] = mapped_column(String)
    right_metric: Mapped[str] = mapped_column(String)
    approved_by: Mapped[str] = mapped_column(String)
    created_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("left_metric", "right_metric", name="uq_alias_pair"),)


class DependencyRecord(Base):
    __tablename__ = "dependencies"
    dependency_id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    deal_id: Mapped[str] = mapped_column(String, index=True)
    source_key: Mapped[str] = mapped_column(String, index=True)
    target_key: Mapped[str] = mapped_column(String, index=True)
    kind: Mapped[str] = mapped_column(String)
    __table_args__ = (UniqueConstraint("deal_id", "source_key", "target_key", "kind", name="uq_dependency"),)


class EditOperationRecord(Base):
    __tablename__ = "edit_operations"
    operation_id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.run_id"), index=True)
    candidate_id: Mapped[str] = mapped_column(String, index=True)
    target: Mapped[str] = mapped_column(String)
    evidence: Mapped[str] = mapped_column(String)
    operation: Mapped[str] = mapped_column(String)
    old_value: Mapped[Any] = mapped_column(JSON, nullable=True)
    new_value: Mapped[Any] = mapped_column(JSON, nullable=True)
    review_required: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String, default="PENDING")
    idempotency_key: Mapped[str] = mapped_column(String, unique=True)


class Store:
    def __init__(self, database_url: str):
        self.engine: Engine = create_engine(database_url, future=True)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False, class_=Session)
        Base.metadata.create_all(self.engine)

    @contextmanager
    def write(self) -> Iterator[Session]:
        with self.sessions.begin() as session:
            yield session

    def _run(self, session: Session, run_id: str) -> RunRecord:
        run = session.get(RunRecord, run_id)
        if run is None:
            raise DomainError(f"Run not found: {run_id}")
        return run

    @staticmethod
    def _run_dict(run: RunRecord) -> dict[str, Any]:
        return {
            "run_id": run.run_id,
            "deal_id": run.deal_id,
            "package_version": run.package_version,
            "status": run.status,
            "stage": run.stage,
            "state_revision": run.state_revision,
            "current_candidate_id": run.current_candidate_id,
            "review_round": run.review_round,
            "attempts": run.attempts,
            "max_attempts": run.max_attempts,
            "max_rounds": run.max_rounds,
        }

    @staticmethod
    def _event(session: Session, run_id: str, revision: int, event_type: str, actor: str, payload: dict[str, Any], key: str | None = None) -> None:
        session.add(EventRecord(run_id=run_id, state_revision=revision, event_type=event_type, actor=actor, payload=payload, idempotency_key=key))

    def register_package(self, version: str, content_hash: str) -> dict[str, Any]:
        with self.write() as session:
            existing = session.get(PackageRecord, version)
            if existing is not None:
                if existing.content_hash != content_hash:
                    raise DomainError("Package version already has a different content hash")
                return {"version": version, "content_hash": content_hash}
            session.add(PackageRecord(version=version, content_hash=content_hash))
            return {"version": version, "content_hash": content_hash}

    def create_run(self, request: RunCreate) -> dict[str, Any]:
        with self.write() as session:
            if session.get(PackageRecord, request.package_version) is None:
                raise DomainError(f"Unknown package version: {request.package_version}")
            run = RunRecord(
                run_id=new_id(), deal_id=request.deal_id, package_version=request.package_version,
                status=RunStatus.CREATED.value, stage=RunStage.INGEST.value,
                max_attempts=request.max_attempts, max_rounds=request.max_rounds,
            )
            session.add(run)
            session.flush()
            self._event(session, run.run_id, 0, "RUN_CREATED", "system", {"deal_id": run.deal_id, "package_version": run.package_version})
            return self._run_dict(run)

    def get_run(self, run_id: str) -> dict[str, Any]:
        with self.sessions() as session:
            result = self._run_dict(self._run(session, run_id))
            open_count = session.query(IssueRecord).filter(
                IssueRecord.run_id == run_id,
                IssueRecord.status != IssueStatus.CLOSED.value,
                IssueRecord.severity.in_([item.value for item in ACCURACY_SEVERITIES]),
            ).count()
            result["open_accuracy_issues"] = open_count
            result["delivery_blockers"] = self.delivery_blockers(run_id)
            return result

    def transition(self, run_id: str, expected_revision: int, actor: str, idempotency_key: str, status: RunStatus | None = None, stage: RunStage | None = None, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if status is None and stage is None:
            raise DomainError("A status or stage transition is required")
        with self.write() as session:
            duplicate = session.scalar(select(EventRecord).where(EventRecord.run_id == run_id, EventRecord.idempotency_key == idempotency_key))
            if duplicate is not None:
                return self._run_dict(self._run(session, run_id))
            run = self._run(session, run_id)
            if run.state_revision != expected_revision:
                raise DomainError(f"Stale state revision: expected {expected_revision}, actual {run.state_revision}")
            target_status = status or RunStatus(run.status)
            target_stage = stage or RunStage(run.stage)
            ensure_transition(RunStatus(run.status), target_status)
            ensure_stage_transition(RunStage(run.stage), target_stage)
            if target_status == RunStatus.READY_FOR_APPROVAL:
                blockers = self.delivery_blockers(run_id)
                if blockers:
                    raise DomainError("Delivery is not ready: " + "; ".join(blockers))
            if target_status == RunStatus.COMPLETED:
                approval = session.scalar(select(ApprovalRecord).where(ApprovalRecord.run_id == run_id, ApprovalRecord.kind == "COMPLETION", ApprovalRecord.decision == "APPROVED"))
                if approval is None:
                    raise DomainError("Completion approval is required")
            new_revision = expected_revision + 1
            result = session.execute(
                update(RunRecord)
                .where(RunRecord.run_id == run_id, RunRecord.state_revision == expected_revision)
                .values(status=target_status.value, stage=target_stage.value, state_revision=new_revision)
            )
            if result.rowcount != 1:
                raise DomainError("Concurrent run transition detected")
            self._event(session, run_id, new_revision, "TRANSITION", actor, {"status": target_status.value, "stage": target_stage.value, **(payload or {})}, idempotency_key)
            return self._run_dict(self._run(session, run_id))

    def cancel(self, run_id: str, expected_revision: int, actor: str, reason: str, idempotency_key: str) -> dict[str, Any]:
        return self.transition(run_id, expected_revision, actor, idempotency_key, RunStatus.CANCELLED, payload={"reason": reason})

    def add_branch(self, run_id: str, key: str, kind: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
        with self.write() as session:
            self._run(session, run_id)
            existing = session.scalar(select(BranchRecord).where(BranchRecord.run_id == run_id, BranchRecord.key == key))
            if existing is not None:
                return self._branch_dict(existing)
            branch = BranchRecord(run_id=run_id, key=key, kind=kind, details=details or {})
            session.add(branch)
            session.flush()
            self._event(session, run_id, self._run(session, run_id).state_revision, "BRANCH_ADDED", "system", {"key": key, "kind": kind})
            return self._branch_dict(branch)

    @staticmethod
    def _branch_dict(branch: BranchRecord) -> dict[str, Any]:
        return {"branch_id": branch.branch_id, "run_id": branch.run_id, "key": branch.key, "kind": branch.kind, "stage": branch.stage, "state": branch.state, "revision": branch.revision, "details": branch.details}

    def set_branch_state(self, run_id: str, key: str, expected_revision: int, state: BranchState, stage: RunStage | None = None) -> dict[str, Any]:
        with self.write() as session:
            branch = session.scalar(select(BranchRecord).where(BranchRecord.run_id == run_id, BranchRecord.key == key))
            if branch is None:
                raise DomainError(f"Branch not found: {key}")
            if branch.revision != expected_revision:
                raise DomainError("Stale branch revision")
            result = session.execute(
                update(BranchRecord).where(BranchRecord.branch_id == branch.branch_id, BranchRecord.revision == expected_revision)
                .values(state=state.value, stage=(stage or RunStage(branch.stage)).value, revision=expected_revision + 1)
            )
            if result.rowcount != 1:
                raise DomainError("Concurrent branch update detected")
            self._event(session, run_id, self._run(session, run_id).state_revision, "BRANCH_TRANSITION", "system", {"key": key, "state": state.value})
            return self._branch_dict(session.get(BranchRecord, branch.branch_id))

    def list_branches(self, run_id: str) -> list[dict[str, Any]]:
        with self.sessions() as session:
            rows = session.scalars(select(BranchRecord).where(BranchRecord.run_id == run_id).order_by(BranchRecord.key)).all()
            return [self._branch_dict(row) for row in rows]

    def raise_issue(self, run_id: str, severity: IssueSeverity, title: str, description: str, sources: list[str], dependents: list[str], candidate_id: str | None = None) -> dict[str, Any]:
        with self.write() as session:
            run = self._run(session, run_id)
            issue = IssueRecord(run_id=run_id, candidate_id=candidate_id, severity=severity.value, title=title, description=description, sources=sources, dependents=dependents)
            session.add(issue)
            if severity in ACCURACY_SEVERITIES and dependents:
                session.execute(update(BranchRecord).where(BranchRecord.run_id == run_id, BranchRecord.key.in_(dependents)).values(state=BranchState.BLOCKED.value))
            session.flush()
            self._event(session, run_id, run.state_revision, "ISSUE_RAISED_IMMEDIATE_ALERT", "system", {"issue_id": issue.issue_id, "severity": severity.value, "dependents": dependents})
            return self._issue_dict(issue)

    @staticmethod
    def _issue_dict(issue: IssueRecord) -> dict[str, Any]:
        return {
            "issue_id": issue.issue_id, "run_id": issue.run_id, "candidate_id": issue.candidate_id,
            "severity": issue.severity, "status": issue.status, "title": issue.title,
            "description": issue.description, "sources": issue.sources, "dependents": issue.dependents,
            "resolution": issue.resolution,
        }

    def resolve_issue(self, issue_id: str, actor: str, decision: str, evidence: str) -> dict[str, Any]:
        with self.write() as session:
            issue = session.get(IssueRecord, issue_id)
            if issue is None:
                raise DomainError("Issue not found")
            if issue.status == IssueStatus.CLOSED.value:
                raise DomainError("Issue is already closed")
            issue.status = IssueStatus.RESOLVED_PENDING_RECHECK.value
            issue.resolution = {"actor": actor, "decision": decision, "evidence": evidence, "timestamp": utcnow().isoformat()}
            session.execute(update(BranchRecord).where(BranchRecord.run_id == issue.run_id, BranchRecord.key.in_(issue.dependents), BranchRecord.state == BranchState.BLOCKED.value).values(state=BranchState.ELIGIBLE.value))
            self._event(session, issue.run_id, self._run(session, issue.run_id).state_revision, "ISSUE_RESOLUTION_PROPOSED", actor, {"issue_id": issue_id, "decision": decision, "evidence": evidence})
            return self._issue_dict(issue)

    def verify_issue(self, issue_id: str, accepted: bool, actor: str = "critic") -> dict[str, Any]:
        with self.write() as session:
            issue = session.get(IssueRecord, issue_id)
            if issue is None:
                raise DomainError("Issue not found")
            if issue.status != IssueStatus.RESOLVED_PENDING_RECHECK.value:
                raise DomainError("Issue requires a proposed resolution before verification")
            issue.status = IssueStatus.CLOSED.value if accepted else IssueStatus.IN_REVIEW.value
            self._event(session, issue.run_id, self._run(session, issue.run_id).state_revision, "ISSUE_VERIFIED" if accepted else "ISSUE_RETURNED", actor, {"issue_id": issue_id})
            return self._issue_dict(issue)

    def create_candidate(self, run_id: str, expected_revision: int, idempotency_key: str) -> dict[str, Any]:
        with self.write() as session:
            duplicate = session.scalar(select(EventRecord).where(EventRecord.run_id == run_id, EventRecord.idempotency_key == idempotency_key))
            if duplicate is not None:
                run = self._run(session, run_id)
                return {"candidate_id": run.current_candidate_id, "attempt": run.attempts, "state_revision": run.state_revision}
            run = self._run(session, run_id)
            if run.state_revision != expected_revision:
                raise DomainError("Stale state revision")
            if run.status != RunStatus.ACTIVE.value:
                raise DomainError("Candidates can only be created while the run is ACTIVE")
            if run.attempts >= run.max_attempts:
                raise DomainError("Candidate attempt budget exhausted")
            if run.review_round >= run.max_rounds:
                raise DomainError("Review round budget exhausted")
            candidate_id = new_id()
            result = session.execute(
                update(RunRecord)
                .where(RunRecord.run_id == run_id, RunRecord.state_revision == expected_revision)
                .values(current_candidate_id=candidate_id, attempts=run.attempts + 1, state_revision=expected_revision + 1, stage=RunStage.GENERATE.value)
            )
            if result.rowcount != 1:
                raise DomainError("Concurrent candidate creation detected")
            self._event(session, run_id, expected_revision + 1, "CANDIDATE_CREATED", "orchestrator", {"candidate_id": candidate_id, "attempt": run.attempts + 1}, idempotency_key)
            return {"candidate_id": candidate_id, "attempt": run.attempts + 1, "state_revision": expected_revision + 1}

    def add_artifact(self, run_id: str, candidate_id: str, version: int, local_reference: str, sha256: str) -> dict[str, Any]:
        with self.write() as session:
            run = self._run(session, run_id)
            if run.current_candidate_id != candidate_id:
                raise DomainError("Artifact belongs to a superseded candidate")
            artifact = ArtifactRecord(run_id=run_id, candidate_id=candidate_id, version=version, local_reference=local_reference, sha256=sha256)
            session.add(artifact)
            session.flush()
            self._event(session, run_id, self._run(session, run_id).state_revision, "ARTIFACT_REGISTERED", "worker", {"artifact_id": artifact.artifact_id, "sha256": sha256})
            return self._artifact_dict(artifact)

    @staticmethod
    def _artifact_dict(artifact: ArtifactRecord) -> dict[str, Any]:
        return {"artifact_id": artifact.artifact_id, "run_id": artifact.run_id, "candidate_id": artifact.candidate_id, "version": artifact.version, "local_reference": artifact.local_reference, "sha256": artifact.sha256, "state": artifact.state, "word_revision_count": artifact.word_revision_count, "diagnostics": artifact.diagnostics}

    def verify_artifact(self, artifact_id: str, sha256: str, revision_count: int, diagnostics: dict[str, Any] | None = None) -> dict[str, Any]:
        mismatch = False
        with self.write() as session:
            artifact = session.get(ArtifactRecord, artifact_id)
            if artifact is None:
                raise DomainError("Artifact not found")
            if artifact.sha256 != sha256:
                mismatch = True
                artifact.state = ArtifactState.QUARANTINED.value
                self._event(session, artifact.run_id, self._run(session, artifact.run_id).state_revision, "ARTIFACT_QUARANTINED", "worker", {"artifact_id": artifact_id, "reason": "hash mismatch"})
            else:
                artifact.state = ArtifactState.VERIFIED.value
                artifact.word_revision_count = revision_count
                artifact.diagnostics = diagnostics or {}
                self._event(session, artifact.run_id, self._run(session, artifact.run_id).state_revision, "ARTIFACT_VERIFIED", "worker", {"artifact_id": artifact_id, "revision_count": revision_count})
        if mismatch:
            raise DomainError("Artifact hash mismatch; quarantined")
        return self._artifact_dict(artifact)

    def quarantine_artifact(self, artifact_id: str, reason: str) -> dict[str, Any]:
        with self.write() as session:
            artifact = session.get(ArtifactRecord, artifact_id)
            if artifact is None:
                raise DomainError("Artifact not found")
            artifact.state = ArtifactState.QUARANTINED.value
            artifact.diagnostics = {**artifact.diagnostics, "quarantine_reason": reason}
            self._event(session, artifact.run_id, self._run(session, artifact.run_id).state_revision, "ARTIFACT_QUARANTINED", "system", {"artifact_id": artifact_id, "reason": reason})
            return self._artifact_dict(artifact)

    def add_critic_report(self, report: CriticReport) -> dict[str, Any]:
        with self.write() as session:
            run = self._run(session, report.run_id)
            if run.current_candidate_id != report.candidate_id:
                raise DomainError("Critic report belongs to a superseded candidate")
            round_no = run.review_round + 1
            row = CriticRecord(run_id=report.run_id, candidate_id=report.candidate_id, round_no=round_no, critic=report.critic, verdict=report.verdict, findings=report.findings)
            session.add(row)
            session.flush()
            return {"report_id": row.report_id, "round_no": row.round_no, "critic": row.critic, "verdict": row.verdict}

    def seal_critic_round(self, run_id: str) -> dict[str, Any]:
        with self.write() as session:
            run = self._run(session, run_id)
            reports = session.scalars(select(CriticRecord).where(CriticRecord.run_id == run_id, CriticRecord.candidate_id == run.current_candidate_id, CriticRecord.round_no == run.review_round + 1)).all()
            critics = {report.critic for report in reports}
            missing = set(REQUIRED_CRITICS) - critics
            if missing:
                raise DomainError(f"Missing critics: {sorted(missing)}")
            run.review_round += 1
            verdict = "ACCEPT" if all(report.verdict == "ACCEPT" for report in reports) else "REVISE"
            self._event(session, run_id, run.state_revision, "CRITIC_ROUND_SEALED", "critic", {"round_no": run.review_round, "verdict": verdict})
            return {"round_no": run.review_round, "verdict": verdict}

    def add_approval(self, run_id: str, approval: Approval) -> dict[str, Any]:
        with self.write() as session:
            run = self._run(session, run_id)
            if str(approval.kind) == "COMPLETION" and run.status != RunStatus.READY_FOR_APPROVAL.value:
                raise DomainError("Run is not ready for completion approval")
            row = ApprovalRecord(run_id=run_id, kind=str(approval.kind), actor=approval.actor, decision=approval.decision, evidence=approval.evidence)
            session.add(row)
            session.flush()
            self._event(session, run_id, run.state_revision, "APPROVAL_RECORDED", approval.actor, {"kind": str(approval.kind), "decision": approval.decision})
            return {"approval_id": row.approval_id, "kind": row.kind, "decision": row.decision, "actor": row.actor}

    def complete(self, run_id: str, expected_revision: int, approval: Approval, idempotency_key: str) -> dict[str, Any]:
        if approval.decision != "APPROVED" or str(approval.kind) != "COMPLETION":
            raise DomainError("An approved COMPLETION decision is required")
        with self.write() as session:
            duplicate = session.scalar(select(EventRecord).where(EventRecord.run_id == run_id, EventRecord.idempotency_key == idempotency_key))
            if duplicate is not None:
                return self._run_dict(self._run(session, run_id))
            run = self._run(session, run_id)
            if run.state_revision != expected_revision:
                raise DomainError("Stale state revision")
            if run.status != RunStatus.READY_FOR_APPROVAL.value:
                raise DomainError("Run is not ready for completion")
            blockers = self.delivery_blockers(run_id)
            if blockers:
                raise DomainError("Delivery is not ready: " + "; ".join(blockers))
            approval_row = ApprovalRecord(run_id=run_id, kind="COMPLETION", actor=approval.actor, decision=approval.decision, evidence=approval.evidence)
            session.add(approval_row)
            session.flush()
            ensure_transition(RunStatus(run.status), RunStatus.COMPLETED)
            ensure_stage_transition(RunStage(run.stage), RunStage.EXPORT)
            result = session.execute(
                update(RunRecord)
                .where(RunRecord.run_id == run_id, RunRecord.state_revision == expected_revision)
                .values(status=RunStatus.COMPLETED.value, stage=RunStage.EXPORT.value, state_revision=expected_revision + 1)
            )
            if result.rowcount != 1:
                raise DomainError("Concurrent completion detected")
            self._event(session, run_id, expected_revision + 1, "COMPLETED_WITH_APPROVAL", approval.actor, {"approval_id": approval_row.approval_id}, idempotency_key)
            return self._run_dict(self._run(session, run_id))

    def delivery_blockers(self, run_id: str) -> list[str]:
        with self.sessions() as session:
            run = self._run(session, run_id)
            blockers: list[str] = []
            open_issues = session.query(IssueRecord).filter(
                IssueRecord.run_id == run_id,
                IssueRecord.status != IssueStatus.CLOSED.value,
                IssueRecord.severity.in_([item.value for item in ACCURACY_SEVERITIES]),
            ).count()
            if open_issues:
                blockers.append(f"{open_issues} accuracy issues remain open")
            if run.current_candidate_id is None:
                blockers.append("No candidate exists")
                return blockers
            verified = session.query(ArtifactRecord).filter(ArtifactRecord.run_id == run_id, ArtifactRecord.candidate_id == run.current_candidate_id, ArtifactRecord.state == ArtifactState.VERIFIED.value).count()
            if verified == 0:
                blockers.append("No verified candidate artifact")
            reports = session.scalars(select(CriticRecord).where(CriticRecord.run_id == run_id, CriticRecord.candidate_id == run.current_candidate_id, CriticRecord.round_no == run.review_round)).all()
            by_critic = {report.critic: report.verdict for report in reports}
            missing = set(REQUIRED_CRITICS) - set(by_critic)
            if missing:
                blockers.append(f"Missing accepted critics: {sorted(missing)}")
            else:
                rejected = [critic for critic, verdict in by_critic.items() if verdict != "ACCEPT"]
                if rejected:
                    blockers.append(f"Critics requiring revision: {rejected}")
            return blockers

    def register_worker(self, worker_id: str, device_name: str, package_version: str, lease_seconds: int, run_id: str | None = None) -> dict[str, Any]:
        with self.write() as session:
            if session.get(PackageRecord, package_version) is None:
                raise DomainError("Unknown package version")
            worker = session.get(WorkerRecord, worker_id)
            if worker is None:
                worker = WorkerRecord(worker_id=worker_id, device_name=device_name, package_version=package_version)
                session.add(worker)
            worker.package_version = package_version
            worker.run_id = run_id
            worker.fencing_token = (worker.fencing_token or 0) + 1
            worker.lease_seconds = lease_seconds
            worker.expires_at = utcnow() + timedelta(seconds=lease_seconds)
            worker.status = "LEASED"
            worker.current_submission_id = None
            return {"worker_id": worker_id, "fencing_token": worker.fencing_token, "expires_at": worker.expires_at.isoformat()}

    def _validate_worker(self, session: Session, worker_id: str, fencing_token: int) -> WorkerRecord:
        worker = session.get(WorkerRecord, worker_id)
        if worker is None or worker.status not in {"LEASED", "BUSY"}:
            raise DomainError("Worker has no active lease")
        if worker.fencing_token != fencing_token:
            raise DomainError("Stale fencing token")
        if worker.expires_at is not None and worker.expires_at.replace(tzinfo=worker.expires_at.tzinfo or utcnow().tzinfo) <= utcnow():
            worker.status = "EXPIRED"
            raise DomainError("Worker lease expired")
        return worker

    def heartbeat_worker(self, worker_id: str, fencing_token: int) -> dict[str, Any]:
        with self.write() as session:
            worker = self._validate_worker(session, worker_id, fencing_token)
            worker.expires_at = utcnow() + timedelta(seconds=worker.lease_seconds)
            return {"worker_id": worker_id, "fencing_token": fencing_token, "expires_at": worker.expires_at.isoformat()}

    def assign_submission(self, run_id: str, candidate_id: str, role: str, payload: dict[str, Any], idempotency_key: str) -> dict[str, Any]:
        with self.write() as session:
            existing = session.scalar(select(SubmissionRecord).where(SubmissionRecord.idempotency_key == idempotency_key))
            if existing is not None:
                return self._submission_dict(existing)
            row = SubmissionRecord(run_id=run_id, candidate_id=candidate_id, role=role, payload=payload, idempotency_key=idempotency_key)
            session.add(row)
            session.flush()
            self._event(session, run_id, self._run(session, run_id).state_revision, "SUBMISSION_ASSIGNED", "orchestrator", {"submission_id": row.submission_id, "role": role})
            return self._submission_dict(row)

    @staticmethod
    def _submission_dict(row: SubmissionRecord) -> dict[str, Any]:
        return {"submission_id": row.submission_id, "run_id": row.run_id, "candidate_id": row.candidate_id, "idempotency_key": row.idempotency_key, "role": row.role, "payload": row.payload, "result": row.result, "status": row.status, "worker_id": row.worker_id, "fencing_token": row.fencing_token}

    def poll_submission(self, worker_id: str, fencing_token: int) -> dict[str, Any] | None:
        with self.write() as session:
            worker = self._validate_worker(session, worker_id, fencing_token)
            query = select(SubmissionRecord).where(SubmissionRecord.status == SubmissionStatus.PENDING.value)
            if worker.run_id is not None:
                query = query.where(SubmissionRecord.run_id == worker.run_id)
            row = session.scalar(query.order_by(SubmissionRecord.created_at))
            if row is None:
                worker.status = "LEASED"
                return None
            row.status = SubmissionStatus.RUNNING.value
            row.worker_id = worker_id
            row.fencing_token = fencing_token
            worker.current_submission_id = row.submission_id
            worker.status = "BUSY"
            return self._submission_dict(row)

    def complete_submission(self, worker_id: str, fencing_token: int, idempotency_key: str, success: bool, result: dict[str, Any]) -> dict[str, Any]:
        with self.write() as session:
            worker = self._validate_worker(session, worker_id, fencing_token)
            row = session.scalar(select(SubmissionRecord).where(SubmissionRecord.idempotency_key == idempotency_key))
            if row is None:
                raise DomainError("Unknown submission")
            if row.status == SubmissionStatus.VERIFIED.value:
                return self._submission_dict(row)
            if row.status != SubmissionStatus.RUNNING.value or row.worker_id != worker_id or row.fencing_token != fencing_token or worker.current_submission_id != row.submission_id:
                row.status = SubmissionStatus.QUARANTINED.value
                row.result = {"reason": "Late, duplicate, or stale worker result", "received": result}
                raise DomainError("Result quarantined as stale or duplicate")
            row.status = SubmissionStatus.VERIFIED.value if success else SubmissionStatus.FAILED.value
            row.result = result
            row.processed_at = utcnow()
            worker.current_submission_id = None
            worker.status = "LEASED"
            self._event(session, row.run_id, self._run(session, row.run_id).state_revision, "SUBMISSION_COMPLETED", worker_id, {"submission_id": row.submission_id, "success": success})
            return self._submission_dict(row)

    def add_source_version(self, deal_id: str, document_type: str, entity: str, scope: str, period: str, unit: str, audit_status: str, local_reference: str, sha256: str) -> dict[str, Any]:
        with self.write() as session:
            existing = session.scalar(select(SourceVersionRecord).where(SourceVersionRecord.deal_id == deal_id, SourceVersionRecord.local_reference == local_reference, SourceVersionRecord.sha256 == sha256))
            if existing is not None:
                return self._source_dict(existing)
            latest = session.scalar(select(SourceVersionRecord).where(SourceVersionRecord.deal_id == deal_id, SourceVersionRecord.local_reference == local_reference).order_by(SourceVersionRecord.version.desc()))
            version = 1 if latest is None else latest.version + 1
            row = SourceVersionRecord(deal_id=deal_id, document_type=document_type, entity=entity, scope=scope, period=period, unit=unit, audit_status=audit_status, local_reference=local_reference, sha256=sha256, version=version)
            session.add(row)
            session.flush()
            return self._source_dict(row)

    @staticmethod
    def _source_dict(row: SourceVersionRecord) -> dict[str, Any]:
        return {"source_version_id": row.source_version_id, "deal_id": row.deal_id, "document_type": row.document_type, "entity": row.entity, "scope": row.scope, "period": row.period, "unit": row.unit, "audit_status": row.audit_status, "local_reference": row.local_reference, "sha256": row.sha256, "version": row.version}

    def get_source_version(self, source_version_id: str) -> dict[str, Any]:
        with self.sessions() as session:
            row = session.get(SourceVersionRecord, source_version_id)
            if row is None:
                raise DomainError("Source version not found")
            return self._source_dict(row)

    def add_fact(self, deal_id: str, metric: str, entity: str, scope: str, period: str, period_kind: str) -> str:
        with self.write() as session:
            existing = session.scalar(select(FactRecord).where(FactRecord.deal_id == deal_id, FactRecord.metric == metric, FactRecord.entity == entity, FactRecord.scope == scope, FactRecord.period == period, FactRecord.period_kind == period_kind))
            if existing is not None:
                return existing.fact_id
            row = FactRecord(deal_id=deal_id, metric=metric, entity=entity, scope=scope, period=period, period_kind=period_kind)
            session.add(row)
            session.flush()
            return row.fact_id

    def add_fact_version(self, fact_id: str, value: str, unit: str, source_version_id: str, source_location: str, approved: bool = False) -> dict[str, Any]:
        with self.write() as session:
            latest = session.scalar(select(FactVersionRecord).where(FactVersionRecord.fact_id == fact_id).order_by(FactVersionRecord.version.desc()))
            row = FactVersionRecord(fact_id=fact_id, version=1 if latest is None else latest.version + 1, value=value, unit=unit, source_version_id=source_version_id, source_location=source_location, approved=approved)
            session.add(row)
            session.flush()
            return {"fact_version_id": row.fact_version_id, "fact_id": fact_id, "version": row.version, "approved": approved}

    def add_alias(self, left_metric: str, right_metric: str, approved_by: str) -> dict[str, Any]:
        with self.write() as session:
            existing = session.scalar(select(AliasRecord).where(AliasRecord.left_metric == left_metric, AliasRecord.right_metric == right_metric))
            if existing is not None:
                return {"alias_id": existing.alias_id, "approved_by": existing.approved_by}
            row = AliasRecord(left_metric=left_metric, right_metric=right_metric, approved_by=approved_by)
            session.add(row)
            session.flush()
            return {"alias_id": row.alias_id, "approved_by": approved_by}

    def add_dependency(self, deal_id: str, source_key: str, target_key: str, kind: str) -> dict[str, Any]:
        with self.write() as session:
            existing = session.scalar(select(DependencyRecord).where(DependencyRecord.deal_id == deal_id, DependencyRecord.source_key == source_key, DependencyRecord.target_key == target_key, DependencyRecord.kind == kind))
            if existing is not None:
                return {"dependency_id": existing.dependency_id}
            row = DependencyRecord(deal_id=deal_id, source_key=source_key, target_key=target_key, kind=kind)
            session.add(row)
            session.flush()
            return {"dependency_id": row.dependency_id}

    def dependent_keys(self, deal_id: str, source_key: str) -> list[str]:
        with self.sessions() as session:
            rows = session.scalars(select(DependencyRecord).where(DependencyRecord.deal_id == deal_id, DependencyRecord.source_key == source_key)).all()
            return [row.target_key for row in rows]

    def add_edit_operation(self, run_id: str, candidate_id: str, operation: Any) -> dict[str, Any]:
        with self.write() as session:
            row = EditOperationRecord(run_id=run_id, candidate_id=candidate_id, target=operation.target, evidence=operation.evidence, operation=operation.operation, old_value=operation.old_value, new_value=operation.new_value, review_required=operation.review_required, idempotency_key=operation.idempotency_key)
            session.add(row)
            session.flush()
            return {"operation_id": row.operation_id, "idempotency_key": row.idempotency_key, "status": row.status}

    def list_issues(self, run_id: str) -> list[dict[str, Any]]:
        with self.sessions() as session:
            rows = session.scalars(select(IssueRecord).where(IssueRecord.run_id == run_id).order_by(IssueRecord.created_at)).all()
            return [self._issue_dict(row) for row in rows]

    def list_artifacts(self, run_id: str, candidate_id: str | None = None) -> list[dict[str, Any]]:
        with self.sessions() as session:
            query = select(ArtifactRecord).where(ArtifactRecord.run_id == run_id)
            if candidate_id is not None:
                query = query.where(ArtifactRecord.candidate_id == candidate_id)
            rows = session.scalars(query.order_by(ArtifactRecord.version)).all()
            return [self._artifact_dict(row) for row in rows]

    def list_submissions(self, run_id: str) -> list[dict[str, Any]]:
        with self.sessions() as session:
            rows = session.scalars(select(SubmissionRecord).where(SubmissionRecord.run_id == run_id).order_by(SubmissionRecord.created_at)).all()
            return [self._submission_dict(row) for row in rows]

    def events(self, run_id: str) -> list[dict[str, Any]]:
        with self.sessions() as session:
            rows = session.scalars(select(EventRecord).where(EventRecord.run_id == run_id).order_by(EventRecord.sequence)).all()
            return [{"sequence": row.sequence, "event_id": row.event_id, "state_revision": row.state_revision, "event_type": row.event_type, "actor": row.actor, "payload": row.payload, "created_at": row.created_at.isoformat()} for row in rows]
