from __future__ import annotations

import json
import os
import platform
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .domain import EditOperation
from .openxml_word import LocalArtifactResult, OpenXmlWordEngine, default_artifact_root, open_in_word


class LocalControllerClient:
    def __init__(self, base_url: str, token: str | None = None, timeout: float = 30):
        self.base_url = base_url.rstrip("/") + "/"
        self.token = token
        self.timeout = timeout
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(self, method: str, path: str, payload: Any = None, params: dict[str, Any] | None = None) -> Any:
        url = urllib.parse.urljoin(self.base_url, path)
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = None if method == "GET" else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json; charset=utf-8"
        if self.token:
            headers["X-DR-Token"] = self.token
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                body = response.read()
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            try:
                detail = json.loads(body).get("detail", body)
            except json.JSONDecodeError:
                detail = body
            raise RuntimeError(f"Controller returned {exc.code}: {detail}") from exc
        if not body:
            return None
        return json.loads(body)

    def register(self, run_id: str, worker_id: str, package_version: str) -> dict[str, Any]:
        return self.request("POST", f"runs/{run_id}/workers/register", {
            "worker_id": worker_id, "device_name": platform.node() or socket.gethostname(),
            "package_version": package_version, "lease_seconds": 60,
        })

    def heartbeat(self, worker_id: str, fencing_token: int) -> dict[str, Any]:
        return self.request("POST", f"workers/{worker_id}/heartbeat", None, {"fencing_token": fencing_token})

    def poll(self, worker_id: str, fencing_token: int) -> dict[str, Any] | None:
        return self.request("POST", f"workers/{worker_id}/poll", None, {"fencing_token": fencing_token})

    def complete(self, worker_id: str, fencing_token: int, idempotency_key: str, success: bool, result: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", f"workers/{worker_id}/complete", {
            "worker_id": worker_id, "fencing_token": fencing_token,
            "idempotency_key": idempotency_key, "success": success, "result": result,
        })

    def artifacts(self, run_id: str, candidate_id: str) -> list[dict[str, Any]]:
        return self.request("GET", f"runs/{run_id}/artifacts", params={"candidate_id": candidate_id})

    def add_artifact(self, run_id: str, candidate_id: str, version: int, result: LocalArtifactResult) -> dict[str, Any]:
        return self.request("POST", f"runs/{run_id}/artifacts", {
            "candidate_id": candidate_id, "version": version,
            "local_reference": result.path, "sha256": result.sha256,
        })

    def verify_artifact(self, artifact_id: str, result: LocalArtifactResult) -> dict[str, Any]:
        return self.request("POST", f"artifacts/{artifact_id}/verify", {
            "sha256": result.sha256, "revision_count": result.revision_count,
            "diagnostics": {
                "engine": "OPENXML", "platform": platform.platform(),
                "existing_revision_count": result.existing_revision_count,
                "comment_count": result.comment_count,
            },
        })


class LocalWordWorker:
    def __init__(
        self,
        client: LocalControllerClient,
        run_id: str,
        worker_id: str,
        package_version: str = "0.1.0",
        artifact_root: str | Path | None = None,
        open_artifacts: bool = False,
    ):
        self.client = client
        self.run_id = run_id
        self.worker_id = worker_id
        self.package_version = package_version
        self.engine = OpenXmlWordEngine(artifact_root or default_artifact_root(), author=f"DR:{worker_id}")
        self.open_artifacts = open_artifacts
        self.lease: dict[str, Any] | None = None
        self._heartbeat_errors: list[str] = []

    def start(self) -> dict[str, Any]:
        self.lease = self.client.register(self.run_id, self.worker_id, self.package_version)
        return self.lease

    def run_once(self) -> dict[str, Any] | None:
        if self.lease is None:
            self.start()
        assert self.lease is not None
        token = self.lease["fencing_token"]
        submission = self.client.poll(self.worker_id, token)
        if submission is None:
            return None
        success = False
        result: dict[str, Any] = {
            "path": "", "sha256": "", "revision_count": 0,
            "existing_revision_count": 0, "comment_count": 0,
            "failures": [], "worker_error": "",
        }
        try:
            source_path = submission["payload"].get("source_path")
            if not source_path:
                raise ValueError("Submission payload is missing source_path")
            operations = [EditOperation.model_validate(item) for item in submission["payload"].get("operations", [])]
            artifact = self.engine.apply_batch(source_path, submission["run_id"], submission["candidate_id"], operations)
            result.update(artifact.to_dict())
            previous = self.client.artifacts(submission["run_id"], submission["candidate_id"])
            registered = next((item for item in previous if item["sha256"] == artifact.sha256), None)
            if registered is None:
                version = max((item["version"] for item in previous), default=0) + 1
                registered = self.client.add_artifact(submission["run_id"], submission["candidate_id"], version, artifact)
            verified = self.client.verify_artifact(registered["artifact_id"], artifact)
            result["artifact_id"] = registered["artifact_id"]
            result["artifact_version"] = registered["version"]
            result["artifact_state"] = verified["state"]
            success = not artifact.failures
            if success and self.open_artifacts:
                try:
                    open_in_word(artifact.path)
                    result["display_requested"] = True
                except Exception as exc:
                    result["display_requested"] = False
                    result["display_error"] = str(exc)
        except Exception as exc:
            result["worker_error"] = str(exc)
            result["failures"] = [str(exc)]
        completed = self.client.complete(self.worker_id, token, submission["idempotency_key"], success, result)
        return completed

    def run_forever(self, poll_seconds: float = 5) -> None:
        if self.lease is None:
            self.start()
        stop = threading.Event()

        def heartbeat() -> None:
            while not stop.wait(15):
                if self.lease is not None:
                    try:
                        self.client.heartbeat(self.worker_id, self.lease["fencing_token"])
                    except Exception as exc:
                        self._heartbeat_errors.append(str(exc))

        thread = threading.Thread(target=heartbeat, name="dr-worker-heartbeat", daemon=True)
        thread.start()
        try:
            while True:
                completed = self.run_once()
                if completed is not None:
                    print(json.dumps(completed, ensure_ascii=False), flush=True)
                else:
                    time.sleep(poll_seconds)
        finally:
            stop.set()
            thread.join(timeout=2)


def default_worker_id() -> str:
    return os.environ.get("DR_WORKER_ID") or f"{socket.gethostname()}:openxml"
