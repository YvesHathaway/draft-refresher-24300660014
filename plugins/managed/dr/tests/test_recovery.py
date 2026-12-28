from datetime import timedelta

import pytest
from sqlalchemy import select

from dr_controller.domain import (
    Approval,
    ArtifactState,
    BranchState,
    ReconciliationBucket,
    RunStatus,
    new_id,
    utcnow,
)
from dr_controller.recovery import RecoveryService
from dr_controller.ingestion import SourceManifest
from dr_controller.store import WorkerRecord
from openpyxl import Workbook


def test_reconciliation_requeues_abandoned_work(store, run):
    lease = store.register_worker("worker-expired", "test-device", "0.1.0", 5, run["run_id"])
    store.assign_submission(run["run_id"], "candidate-1", "WORD_EXECUTE", {}, "abandoned-operation")
    store.poll_submission("worker-expired", lease["fencing_token"])
    with store.write() as session:
        worker = session.get(WorkerRecord, "worker-expired")
        worker.expires_at = utcnow() - timedelta(seconds=1)
    recovery = RecoveryService(store)
    result = recovery.reconcile(run["run_id"], "0.1.0")
    pending = result["buckets"][ReconciliationBucket.PENDING.value]
    assert any(item.get("requeued") for item in pending)
    submission = store.list_submissions(run["run_id"])[0]
    assert submission["status"] == "PENDING"
    assert submission["worker_id"] is None


def test_package_mismatch_blocks_resume(store, run):
    result = RecoveryService(store).reconcile(run["run_id"], "9.9.9")
    assert not result["package_matches"]
    assert not result["can_resume"]
    assert store.get_run(run["run_id"])["status"] == RunStatus.RECOVERY_REQUIRED.value


def test_inconsistent_artifact_requires_recovery(store, run):
    candidate = store.create_candidate(run["run_id"], run["state_revision"], "recovery-candidate")
    artifact = store.add_artifact(run["run_id"], candidate["candidate_id"], 1, "bad.docx", "e" * 64)
    store.quarantine_artifact(artifact["artifact_id"], "hash mismatch")
    result = RecoveryService(store).reconcile(run["run_id"], "0.1.0")
    assert result["buckets"][ReconciliationBucket.INCONSISTENT.value]
    assert store.get_run(run["run_id"])["status"] == RunStatus.RECOVERY_REQUIRED.value


def test_selective_rebase_preserves_unaffected_branches(store, run):
    store.add_branch(run["run_id"], "source:q1", "source")
    store.add_branch(run["run_id"], "fact:dependent", "fact")
    store.add_branch(run["run_id"], "fact:independent", "fact")
    store.add_dependency(run["deal_id"], "source:q1", "fact:dependent", "CALCULATION")
    recovery = RecoveryService(store)
    result = recovery.request_rebase(run["run_id"], "source:q1", "deal-member")
    assert set(result["affected_branches"]) == {"source:q1", "fact:dependent"}
    branches = {item["key"]: item for item in store.list_branches(run["run_id"])}
    assert branches["source:q1"]["state"] == BranchState.STALE.value
    assert branches["fact:dependent"]["state"] == BranchState.STALE.value
    assert branches["fact:independent"]["state"] == BranchState.ELIGIBLE.value
    approved = recovery.approve_rebase(run["run_id"], Approval(actor="deal-member", kind="REBASE", decision="APPROVED", evidence="new source reviewed"))
    assert approved["approved"]
    branches = {item["key"]: item for item in store.list_branches(run["run_id"])}
    assert branches["fact:independent"]["state"] == BranchState.ELIGIBLE.value
    assert branches["fact:dependent"]["state"] == BranchState.ELIGIBLE.value


def test_source_versions_are_immutable_and_idempotent(store):
    first = store.add_source_version("synthetic-deal", "财务报表", "issuer", "合并", "2026Q1", "元", "未审计", "reports/q1.xlsx", "a" * 64)
    same = store.add_source_version("synthetic-deal", "财务报表", "issuer", "合并", "2026Q1", "元", "未审计", "reports/q1.xlsx", "a" * 64)
    assert same["source_version_id"] == first["source_version_id"]
    changed = store.add_source_version("synthetic-deal", "财务报表", "issuer", "合并", "2026Q1", "元", "未审计", "reports/q1.xlsx", "b" * 64)
    assert changed["version"] == first["version"] + 1
    assert changed["source_version_id"] != first["source_version_id"]


def test_changed_source_ingestion_triggers_reviewed_rebase(store, run, tmp_path):
    workbook_path = tmp_path / "q1.xlsx"
    workbook = Workbook()
    workbook.active["A1"] = 100
    workbook.save(workbook_path)
    manifest = SourceManifest(deal_id=run["deal_id"], document_type="财务报表", entity="issuer", scope="合并", period="2026Q1", unit="元", local_reference=str(workbook_path), source_key="source:q1")
    recovery = RecoveryService(store)
    first = recovery.ingest_and_request_rebase(run["run_id"], manifest, "deal-member")
    assert first["rebase"] is None
    workbook = Workbook()
    workbook.active["A1"] = 200
    workbook.save(workbook_path)
    changed = recovery.ingest_and_request_rebase(run["run_id"], manifest, "deal-member")
    assert changed["source"]["version"] == 2
    assert changed["rebase"]["status"] == RunStatus.REBASING.value
    assert store.get_run(run["run_id"])["status"] == RunStatus.REBASING.value


def test_trace_is_rebuilt_from_authoritative_events(store, run, tmp_path):
    trace = tmp_path / "trace.jsonl"
    trace.write_text("not-json\n", encoding="utf-8")
    result = RecoveryService(store).repair_trace(run["run_id"], trace)
    assert result["repaired"]
    assert result["events"] == len(store.events(run["run_id"]))
    second = RecoveryService(store).repair_trace(run["run_id"], trace)
    assert not second["repaired"]
