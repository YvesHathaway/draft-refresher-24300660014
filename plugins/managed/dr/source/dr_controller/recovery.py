from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from sqlalchemy import select

from .domain import (
    Approval,
    ApprovalKind,
    ArtifactState,
    BranchState,
    DomainError,
    ReconciliationBucket,
    RunStatus,
    SubmissionStatus,
    new_id,
    utcnow,
)
from .store import ArtifactRecord, RunRecord, Store, SubmissionRecord, WorkerRecord


class RecoveryService:
    def __init__(self, store: Store):
        self.store = store

    def reconcile(self, run_id: str, active_package_version: str) -> dict[str, Any]:
        run = self.store.get_run(run_id)
        buckets: dict[str, list[dict[str, Any]]] = {bucket.value: [] for bucket in ReconciliationBucket}
        package_matches = run["package_version"] == active_package_version
        with self.store.write() as session:
            submissions = session.scalars(select(SubmissionRecord).where(SubmissionRecord.run_id == run_id)).all()
            for row in submissions:
                item = {"kind": "submission", "id": row.submission_id, "idempotency_key": row.idempotency_key}
                if row.status == SubmissionStatus.VERIFIED.value:
                    buckets[ReconciliationBucket.VERIFIED.value].append(item)
                elif row.status == SubmissionStatus.PENDING.value:
                    buckets[ReconciliationBucket.PENDING.value].append(item)
                elif row.status == SubmissionStatus.FAILED.value:
                    buckets[ReconciliationBucket.MISSING.value].append(item)
                elif row.status == SubmissionStatus.QUARANTINED.value:
                    buckets[ReconciliationBucket.INCONSISTENT.value].append(item)
                elif row.status == SubmissionStatus.RUNNING.value:
                    worker = session.get(WorkerRecord, row.worker_id)
                    if worker is not None and worker.status == "BUSY" and worker.fencing_token == row.fencing_token and worker.expires_at is not None and worker.expires_at.replace(tzinfo=worker.expires_at.tzinfo or utcnow().tzinfo) > utcnow():
                        buckets[ReconciliationBucket.RUNNING.value].append(item)
                    else:
                        row.status = SubmissionStatus.PENDING.value
                        row.worker_id = None
                        row.fencing_token = None
                        if worker is not None:
                            worker.status = "EXPIRED"
                            worker.current_submission_id = None
                        buckets[ReconciliationBucket.PENDING.value].append({**item, "requeued": True})
            artifacts = session.scalars(select(ArtifactRecord).where(ArtifactRecord.run_id == run_id)).all()
            for row in artifacts:
                item = {"kind": "artifact", "id": row.artifact_id, "candidate_id": row.candidate_id}
                if row.state == ArtifactState.VERIFIED.value:
                    buckets[ReconciliationBucket.VERIFIED.value].append(item)
                elif row.state == ArtifactState.PENDING.value:
                    buckets[ReconciliationBucket.PENDING.value].append(item)
                elif row.state == ArtifactState.STALE.value:
                    buckets[ReconciliationBucket.MISSING.value].append(item)
                elif row.state == ArtifactState.QUARANTINED.value:
                    buckets[ReconciliationBucket.INCONSISTENT.value].append(item)
            if run["current_candidate_id"] and not any(item.get("candidate_id") == run["current_candidate_id"] for item in buckets[ReconciliationBucket.VERIFIED.value]):
                buckets[ReconciliationBucket.MISSING.value].append({"kind": "candidate_artifact", "id": run["current_candidate_id"]})
        inconsistent = bool(buckets[ReconciliationBucket.INCONSISTENT.value]) or not package_matches
        terminal = run["status"] in {RunStatus.COMPLETED.value, RunStatus.EXHAUSTED.value, RunStatus.CANCELLED.value}
        if inconsistent and not terminal:
            self.store.transition(
                run_id, run["state_revision"], "recovery", f"recovery-required:{run_id}:{new_id()}",
                status=RunStatus.RECOVERY_REQUIRED,
            )
        elif run["status"] == RunStatus.RECOVERY_REQUIRED.value:
            self.store.transition(
                run_id, run["state_revision"], "recovery", f"recovered:{run_id}:{new_id()}",
                status=RunStatus.ACTIVE,
            )
        return {
            "run_id": run_id,
            "package_matches": package_matches,
            "can_resume": package_matches and not buckets[ReconciliationBucket.INCONSISTENT.value] and not terminal,
            "buckets": buckets,
        }

    def ingest_and_request_rebase(self, run_id: str, manifest: Any, actor: str) -> dict[str, Any]:
        from .ingestion import SourceIngestor
        source = SourceIngestor(self.store).ingest_for_run(run_id, manifest)
        if source["version"] == 1:
            return {"source": source, "rebase": None}
        rebase = self.request_rebase(run_id, source["branch_key"], actor)
        return {"source": source, "rebase": rebase}

    def request_rebase(self, run_id: str, source_key: str, actor: str) -> dict[str, Any]:
        run = self.store.get_run(run_id)
        deal_id = run["deal_id"]
        affected = [source_key, *self.store.dependent_keys(deal_id, source_key)]
        with self.store.write() as session:
            from .store import BranchRecord
            from sqlalchemy import update
            session.execute(
                update(BranchRecord)
                .where(BranchRecord.run_id == run_id, BranchRecord.key.in_(affected))
                .values(state=BranchState.STALE.value)
            )
        self.store.transition(
            run_id, run["state_revision"], actor, f"rebase-request:{run_id}:{new_id()}",
            status=RunStatus.REBASING,
        )
        return {"run_id": run_id, "source_key": source_key, "affected_branches": affected, "status": RunStatus.REBASING.value}

    def approve_rebase(self, run_id: str, approval: Approval) -> dict[str, Any]:
        if str(approval.kind) != ApprovalKind.REBASE.value:
            raise DomainError("A REBASE approval is required")
        run = self.store.get_run(run_id)
        if run["status"] != RunStatus.REBASING.value:
            raise DomainError("Run is not waiting for rebase approval")
        self.store.add_approval(run_id, approval)
        if approval.decision == "REJECTED":
            return {"run_id": run_id, "status": RunStatus.REBASING.value, "approved": False}
        with self.store.write() as session:
            from .store import BranchRecord
            from sqlalchemy import update
            session.execute(
                update(BranchRecord)
                .where(BranchRecord.run_id == run_id, BranchRecord.state == BranchState.STALE.value)
                .values(state=BranchState.ELIGIBLE.value)
            )
        self.store.transition(
            run_id, run["state_revision"], approval.actor, f"rebase-approved:{run_id}:{new_id()}",
            status=RunStatus.ACTIVE,
        )
        return {"run_id": run_id, "status": RunStatus.ACTIVE.value, "approved": True}

    def repair_trace(self, run_id: str, trace_path: str | Path) -> dict[str, Any]:
        path = Path(trace_path)
        authoritative = self.store.events(run_id)
        valid = True
        if path.exists():
            try:
                lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
                for line in lines:
                    json.loads(line)
                valid = len(lines) == len(authoritative)
            except (OSError, UnicodeError, json.JSONDecodeError):
                valid = False
        else:
            valid = False
        if valid:
            return {"repaired": False, "events": len(authoritative)}
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        with temporary.open("w", encoding="utf-8") as handle:
            for event in authoritative:
                handle.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        return {"repaired": True, "events": len(authoritative)}
