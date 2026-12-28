from concurrent.futures import ThreadPoolExecutor

import pytest

from dr_controller.domain import (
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
    WorkerResult,
)
from dr_controller.orchestrator import Orchestrator
from dr_controller.store import ApprovalRecord


def accept_all_critics(store, run_id, candidate_id, verdict="ACCEPT"):
    for critic in ("DATA_EVIDENCE", "ROBUSTNESS", "EXECUTION", "RISK_CONTROLS"):
        store.add_critic_report(CriticReport(run_id=run_id, candidate_id=candidate_id, critic=critic, verdict=verdict, findings=[]))


def verified_candidate(store, run, verdict="ACCEPT"):
    candidate = store.create_candidate(run["run_id"], run["state_revision"], f"candidate:{run['run_id']}:test")
    artifact = store.add_artifact(run["run_id"], candidate["candidate_id"], 1, "synthetic/output.docx", "b" * 64)
    store.verify_artifact(artifact["artifact_id"], "b" * 64, 3)
    accept_all_critics(store, run["run_id"], candidate["candidate_id"], verdict)
    revision = store.get_run(run["run_id"])["state_revision"]
    for stage in (RunStage.APPLY, RunStage.GATE, RunStage.CRITIQUE):
        store.transition(run["run_id"], revision, "test", f"stage:{run['run_id']}:{stage.value}", stage=stage)
        revision += 1
    store.seal_critic_round(run["run_id"])
    return candidate


def test_verified_delivery_requires_artifact_critics_and_approval(store, orchestrator, run):
    candidate = verified_candidate(store, run)
    run = store.get_run(run["run_id"])
    ready = orchestrator.ready_for_approval(run["run_id"])
    assert ready["status"] == RunStatus.READY_FOR_APPROVAL.value
    completed = orchestrator.complete(run["run_id"], Approval(actor="deal-member", kind="COMPLETION", decision="APPROVED", evidence="reviewed"))
    assert completed["status"] == RunStatus.COMPLETED.value
    assert completed["stage"] == RunStage.EXPORT.value
    assert candidate["candidate_id"] == completed["current_candidate_id"]


def test_stale_completion_does_not_leave_an_approval_record(store, orchestrator, run):
    verified_candidate(store, run)
    ready = orchestrator.ready_for_approval(run["run_id"])
    with pytest.raises(DomainError):
        store.complete(run["run_id"], ready["state_revision"] - 1, Approval(actor="deal-member", kind="COMPLETION", decision="APPROVED"), "stale-completion")
    with store.sessions() as session:
        assert session.query(ApprovalRecord).count() == 0


def test_open_accuracy_issue_blocks_ready_and_preserves_independent_work(store, orchestrator, run):
    store.add_branch(run["run_id"], "fact:affected", "fact")
    store.add_branch(run["run_id"], "fact:independent", "fact")
    issue = store.raise_issue(run["run_id"], IssueSeverity.BLOCKING, "数据冲突", "same-scope conflict", ["source:A1", "source:B1"], ["fact:affected"])
    branches = {item["key"]: item for item in store.list_branches(run["run_id"])}
    assert branches["fact:affected"]["state"] == BranchState.BLOCKED.value
    assert branches["fact:independent"]["state"] == BranchState.ELIGIBLE.value
    run_after_wait = store.get_run(run["run_id"])
    assert run_after_wait["attempts"] == 0
    assert run_after_wait["review_round"] == 0
    with pytest.raises(DomainError):
        orchestrator.ready_for_approval(run["run_id"])
    resolved = store.resolve_issue(issue["issue_id"], "deal-member", "use confirmed source", "approval-note")
    assert resolved["status"] == IssueStatus.RESOLVED_PENDING_RECHECK.value
    closed = store.verify_issue(issue["issue_id"], accepted=True)
    assert closed["status"] == IssueStatus.CLOSED.value


def test_stale_revision_and_duplicate_transition_are_safe(store, run):
    first = store.transition(run["run_id"], 1, "test", "stage-model", stage=RunStage.MODEL)
    assert first["state_revision"] == 2
    duplicate = store.transition(run["run_id"], 1, "test", "stage-model", stage=RunStage.MODEL)
    assert duplicate["state_revision"] == 2
    with pytest.raises(DomainError):
        store.transition(run["run_id"], 1, "test", "different-key", stage=RunStage.GENERATE)


def test_only_one_concurrent_writer_advances_revision(store, run):
    def writer(index):
        try:
            return store.transition(run["run_id"], 1, f"writer-{index}", f"concurrent-{index}", stage=RunStage.MODEL)
        except DomainError:
            return None
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(writer, range(6)))
    assert sum(result is not None for result in results) == 1
    assert store.get_run(run["run_id"])["state_revision"] == 2


def test_attempt_exhaustion_is_not_completion(store):
    orchestrator = Orchestrator(store)
    run = orchestrator.start(RunCreate(deal_id="synthetic-deal", package_version="0.1.0", max_attempts=1, max_rounds=2))
    store.create_candidate(run["run_id"], run["state_revision"], "only-candidate")
    with pytest.raises(DomainError):
        orchestrator.new_candidate(run["run_id"])
    assert store.get_run(run["run_id"])["status"] == RunStatus.EXHAUSTED.value


def test_revise_round_exhaustion(store, orchestrator):
    run = orchestrator.start(RunCreate(deal_id="synthetic-deal", package_version="0.1.0", max_attempts=3, max_rounds=1))
    candidate = store.create_candidate(run["run_id"], run["state_revision"], "candidate-for-revise")
    accept_all_critics(store, run["run_id"], candidate["candidate_id"], verdict="REVISE")
    orchestrator.seal_round(run["run_id"])
    assert store.get_run(run["run_id"])["status"] == RunStatus.EXHAUSTED.value


def test_worker_lease_fencing_and_idempotent_completion(store, run):
    lease = store.register_worker("word-worker", "test-device", "0.1.0", 60, run["run_id"])
    submission = store.assign_submission(run["run_id"], "candidate-1", "WORD_EXECUTE", {"operations": []}, "operation-1")
    polled = store.poll_submission("word-worker", lease["fencing_token"])
    assert polled["idempotency_key"] == submission["idempotency_key"]
    result = store.complete_submission("word-worker", lease["fencing_token"], "operation-1", True, {"artifact_id": "a1"})
    assert result["status"] == "VERIFIED"
    repeated = store.complete_submission("word-worker", lease["fencing_token"], "operation-1", True, {"artifact_id": "a1"})
    assert repeated["status"] == "VERIFIED"
    with pytest.raises(DomainError):
            store.complete_submission("word-worker", lease["fencing_token"] + 1, "operation-1", True, {})


def test_artifact_hash_mismatch_is_rejected(store, run):
    candidate = store.create_candidate(run["run_id"], run["state_revision"], "artifact-candidate")
    artifact = store.add_artifact(run["run_id"], candidate["candidate_id"], 1, "synthetic/output.docx", "c" * 64)
    with pytest.raises(DomainError):
        store.verify_artifact(artifact["artifact_id"], "d" * 64, 1)
    artifacts = store.list_artifacts(run["run_id"])
    assert artifacts[0]["state"] == ArtifactState.QUARANTINED.value
