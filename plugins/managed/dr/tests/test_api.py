import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

os.environ["DR_PACKAGE_CONTENT_HASH"] = "a" * 64
os.environ["DR_DATABASE_URL"] = "sqlite+pysqlite:///.dr/api-import-test.db"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "controller"))
from main import create_app


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(f"sqlite+pysqlite:///{tmp_path / 'api-test.db'}")) as test_client:
        yield test_client


def test_health_and_run_lifecycle_through_real_http_calls(client):
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["package_version"] == "0.1.0"
    response = client.post("/runs", json={"deal_id": "synthetic-api-deal", "package_version": "0.1.0"})
    assert response.status_code == 200, response.text
    run = response.json()
    run_id = run["run_id"]
    assert run["status"] == "ACTIVE"
    status = client.get(f"/runs/{run_id}")
    assert status.status_code == 200
    assert status.json()["run_id"] == run_id


def test_complete_delivery_via_api(client):
    run = client.post("/runs", json={"deal_id": "synthetic-api-deal", "package_version": "0.1.0"}).json()
    run_id = run["run_id"]
    candidate = client.post(f"/runs/{run_id}/candidates").json()
    candidate_id = candidate["candidate_id"]
    artifact = client.post(f"/runs/{run_id}/artifacts", json={
        "candidate_id": candidate_id, "version": 1,
        "local_reference": "synthetic/api.docx", "sha256": "f" * 64,
    }).json()
    verified = client.post(f"/artifacts/{artifact['artifact_id']}/verify", json={"sha256": "f" * 64, "revision_count": 2})
    assert verified.status_code == 200, verified.text
    for critic in ("DATA_EVIDENCE", "ROBUSTNESS", "EXECUTION", "RISK_CONTROLS"):
        response = client.post(f"/runs/{run_id}/critics", json={
            "run_id": run_id, "candidate_id": candidate_id,
            "critic": critic, "verdict": "ACCEPT", "findings": [],
        })
        assert response.status_code == 200, response.text
    sealed = client.post(f"/runs/{run_id}/critics/seal")
    assert sealed.json()["verdict"] == "ACCEPT"
    for stage in ("APPLY", "GATE", "CRITIQUE"):
        revision = client.get(f"/runs/{run_id}").json()["state_revision"]
        response = client.post(f"/runs/{run_id}/transition", json={
            "expected_revision": revision, "actor": "api-test",
            "idempotency_key": f"api-stage:{run_id}:{stage}", "stage": stage,
        })
        assert response.status_code == 200, response.text
    ready = client.post(f"/runs/{run_id}/ready")
    assert ready.status_code == 200, ready.text
    completed = client.post(f"/runs/{run_id}/complete", json={
        "actor": "deal-member", "kind": "COMPLETION",
        "decision": "APPROVED", "evidence": "reviewed via API",
    })
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "COMPLETED"


def test_worker_poll_and_completion_via_api(client):
    run = client.post("/runs", json={"deal_id": "synthetic-api-deal", "package_version": "0.1.0"}).json()
    run_id = run["run_id"]
    lease = client.post(f"/runs/{run_id}/workers/register", json={
        "worker_id": "api-word-worker", "device_name": "api-device",
        "package_version": "0.1.0", "lease_seconds": 60,
    }).json()
    client.post(f"/runs/{run_id}/submissions", params={
        "candidate_id": "candidate-1", "role": "WORD_EXECUTE", "idempotency_key": "api-work-1",
    }, json={"operations": []})
    token = lease["fencing_token"]
    polled = client.post("/workers/api-word-worker/poll", params={"fencing_token": token})
    assert polled.status_code == 200, polled.text
    assert polled.json()["idempotency_key"] == "api-work-1"
    completed = client.post("/workers/api-word-worker/complete", json={
        "worker_id": "api-word-worker", "fencing_token": token,
        "idempotency_key": "api-work-1", "success": True,
        "result": {"artifact_id": "synthetic-artifact"},
    })
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "VERIFIED"


def test_cancel_is_terminal_via_api(client):
    run = client.post("/runs", json={"deal_id": "synthetic-api-deal", "package_version": "0.1.0"}).json()
    run_id = run["run_id"]
    response = client.post(f"/runs/{run_id}/cancel", json={
        "expected_revision": run["state_revision"], "actor": "deal-member",
        "reason": "test cancellation", "idempotency_key": "api-cancel-1",
    })
    assert response.status_code == 200
    assert response.json()["status"] == "CANCELLED"
    reconciliation = client.post(f"/runs/{run_id}/reconcile")
    assert reconciliation.status_code == 200
    assert not reconciliation.json()["can_resume"]
