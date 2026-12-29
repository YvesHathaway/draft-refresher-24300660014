from dr_controller.local_worker import LocalWordWorker
from dr_controller.openxml_word import sha256_file
from helpers import make_docx


class StoreClient:
    def __init__(self, store):
        self.store = store

    def register(self, run_id, worker_id, package_version):
        return self.store.register_worker(worker_id, "test-device", package_version, 60, run_id)

    def poll(self, worker_id, fencing_token):
        return self.store.poll_submission(worker_id, fencing_token)

    def complete(self, worker_id, fencing_token, idempotency_key, success, result):
        return self.store.complete_submission(worker_id, fencing_token, idempotency_key, success, result)

    def artifacts(self, run_id, candidate_id):
        return self.store.list_artifacts(run_id, candidate_id)

    def add_artifact(self, run_id, candidate_id, version, result):
        return self.store.add_artifact(run_id, candidate_id, version, result.path, result.sha256)

    def verify_artifact(self, artifact_id, result):
        return self.store.verify_artifact(artifact_id, result.sha256, result.revision_count, {"engine": "OPENXML"})


def test_local_worker_processes_submission_and_registers_verified_artifact(store, run, tmp_path):
    source = make_docx(tmp_path / "source.docx", paragraphs=["营业收入为1.00万元"], comments=1)
    original_hash = sha256_file(source)
    candidate = store.create_candidate(run["run_id"], run["state_revision"], "local-worker-candidate")
    candidate_id = candidate["candidate_id"]
    operation = {
        "target": "1.00万元", "evidence": "synthetic!A1", "operation": "replace",
        "old_value": "1.00万元", "new_value": "2.00万元", "idempotency_key": "edit-1",
    }
    submission = store.assign_submission(
        run["run_id"], candidate_id, "WORD_EXECUTE",
        {"source_path": str(source), "operations": [operation]}, "submission-1",
    )
    client = StoreClient(store)
    worker = LocalWordWorker(client, run["run_id"], "local-worker", artifact_root=tmp_path / "artifacts")

    lease = worker.start()
    assert lease["fencing_token"] == 1
    completed = worker.run_once()

    assert completed["status"] == "VERIFIED"
    assert completed["result"]["artifact_state"] == "VERIFIED"
    assert completed["result"]["revision_count"] >= 2
    assert completed["result"]["worker_error"] == ""
    assert sha256_file(source) == original_hash
    artifacts = store.list_artifacts(run["run_id"], candidate_id)
    assert len(artifacts) == 1
    assert artifacts[0]["state"] == "VERIFIED"
    assert artifacts[0]["local_reference"] == completed["result"]["path"]
    assert store.list_submissions(run["run_id"])[0]["submission_id"] == submission["submission_id"]

    store.assign_submission(
        run["run_id"], candidate_id, "WORD_EXECUTE",
        {"source_path": str(source), "operations": [operation]}, "submission-retry",
    )
    repeated = worker.run_once()
    assert repeated["status"] == "VERIFIED"
    assert repeated["result"]["artifact_id"] == artifacts[0]["artifact_id"]
    assert len(store.list_artifacts(run["run_id"], candidate_id)) == 1


def test_word_display_error_does_not_fail_verified_document(store, run, tmp_path, monkeypatch):
    source = make_docx(tmp_path / "source.docx", paragraphs=["旧值"])
    candidate = store.create_candidate(run["run_id"], run["state_revision"], "display-error-candidate")
    operation = {
        "target": "旧值", "evidence": "synthetic!A1", "operation": "replace",
        "old_value": "旧值", "new_value": "新值", "idempotency_key": "display-edit",
    }
    store.assign_submission(
        run["run_id"], candidate["candidate_id"], "WORD_EXECUTE",
        {"source_path": str(source), "operations": [operation]}, "display-submission",
    )
    monkeypatch.setattr("dr_controller.local_worker.open_in_word", lambda _: (_ for _ in ()).throw(RuntimeError("Word unavailable")))
    worker = LocalWordWorker(
        StoreClient(store), run["run_id"], "local-worker",
        artifact_root=tmp_path / "artifacts", open_artifacts=True,
    )

    completed = worker.run_once()

    assert completed["status"] == "VERIFIED"
    assert completed["result"]["display_requested"] is False
    assert completed["result"]["display_error"] == "Word unavailable"


def test_local_worker_reports_edit_failure_to_controller(store, run, tmp_path):
    source = make_docx(tmp_path / "source.docx", paragraphs=["原文"])
    candidate = store.create_candidate(run["run_id"], run["state_revision"], "local-worker-failure")
    operation = {
        "target": "不存在", "evidence": "synthetic!A1", "operation": "replace",
        "old_value": "不存在", "new_value": "新值", "idempotency_key": "edit-failure",
    }
    store.assign_submission(
        run["run_id"], candidate["candidate_id"], "WORD_EXECUTE",
        {"source_path": str(source), "operations": [operation]}, "submission-failure",
    )
    worker = LocalWordWorker(StoreClient(store), run["run_id"], "local-worker", artifact_root=tmp_path / "artifacts")

    completed = worker.run_once()

    assert completed["status"] == "FAILED"
    assert "Target text not found" in completed["result"]["worker_error"]
    assert store.list_artifacts(run["run_id"], candidate["candidate_id"]) == []
