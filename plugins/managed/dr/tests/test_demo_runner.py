import json
from pathlib import Path

from dr_controller.demo_runner import (
    default_download_export_dir,
    export_demo_results,
    export_verified_artifact,
    run_demo_case,
)
from dr_controller.domain import RunCreate
from dr_controller.synthetic_documents import generate_simple_demo


class DemoClient:
    def __init__(self, store, orchestrator):
        self.store = store
        self.orchestrator = orchestrator

    def request(self, method, path, payload=None, params=None):
        if path == "runs":
            return self.orchestrator.start(RunCreate.model_validate(payload))
        if path.endswith("/candidates"):
            run_id = path.split("/")[1]
            run = self.store.get_run(run_id)
            return self.store.create_candidate(run_id, run["state_revision"], "demo-candidate")
        if path.endswith("/submissions") and method == "POST":
            run_id = path.split("/")[1]
            return self.store.assign_submission(
                run_id, params["candidate_id"], params["role"], payload, params["idempotency_key"],
            )
        raise ValueError(f"Unsupported test request: {method} {path}")

    def register(self, run_id, worker_id, package_version):
        return self.store.register_worker(worker_id, "demo-device", package_version, 60, run_id)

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


def install_client(monkeypatch, store, orchestrator):
    client = DemoClient(store, orchestrator)
    monkeypatch.setattr("dr_controller.demo_runner.LocalControllerClient", lambda *args: client)
    return client


def test_demo_runner_completes_all_families_with_chinese_summary(store, orchestrator, monkeypatch, tmp_path):
    install_client(monkeypatch, store, orchestrator)
    index = generate_simple_demo(tmp_path / "demo", seed=20261229)
    case = index["cases"][0]
    events = []
    result = run_demo_case(
        case["directory"], "http://local-test", result_directory=tmp_path / "results",
        progress=events.append,
    )

    assert result["总体状态"] == "全部完成"
    assert result["失败数量"] == 0
    assert [item["文件种类"] for item in result["文件"]] == ["计划说明书", "标准条款", "监管协议", "托管协议", "尽调报告"]
    assert all(item["状态"] == "已完成" for item in result["文件"])
    assert all(item["产物状态"] == "VERIFIED" for item in result["文件"])
    assert all(item["修订数量"] > 0 for item in result["文件"])
    assert len(store.list_artifacts(result["运行ID"], result["候选版本ID"])) == 5
    assert len(store.list_submissions(result["运行ID"])) == 5
    summary = Path(result["结果摘要"]).read_text(encoding="utf-8")
    assert "整套材料更新结果" in summary
    assert "全部完成" in summary
    assert events[-1]["步骤"] == "整套材料处理完成"
    assert all("文件种类" in event or event["步骤"] == "整套材料处理完成" for event in events)


def test_demo_runner_continues_after_a_document_failure(store, orchestrator, monkeypatch, tmp_path):
    install_client(monkeypatch, store, orchestrator)
    index = generate_simple_demo(tmp_path / "demo", seed=20261229)
    case = index["cases"][0]
    directory = Path(case["directory"])
    (directory / "旧稿" / "01_计划说明书_旧稿.docx").unlink()

    result = run_demo_case(case["directory"], "http://local-test", result_directory=tmp_path / "results")

    assert result["总体状态"] == "部分完成"
    assert result["失败数量"] == 1
    assert result["文件"][0]["状态"] == "失败"
    assert "找不到旧稿" in result["文件"][0]["错误"]
    assert all(item["状态"] == "已完成" for item in result["文件"][1:])
    assert len(store.list_submissions(result["运行ID"])) == 4
    summary = json.loads((tmp_path / "results" / "案例A_刷稿结果.json").read_text(encoding="utf-8"))
    assert summary["失败数量"] == 1


def test_verified_results_export_to_download_style_directory(store, orchestrator, monkeypatch, tmp_path):
    install_client(monkeypatch, store, orchestrator)
    index = generate_simple_demo(tmp_path / "demo", seed=20261229)
    case = index["cases"][0]
    result = run_demo_case(case["directory"], "http://local-test", result_directory=tmp_path / "results")
    fake_home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(fake_home))
    export_dir = default_download_export_dir(result["案例"])
    assert export_dir.is_relative_to(fake_home / "Downloads" / "DR更新成果")
    exported = export_demo_results(result, export_dir)
    assert exported["导出目录"] == str(export_dir)
    assert len(exported["导出文件"]) == 7
    for item in exported["导出文件"]:
        path = Path(item["路径"])
        assert path.is_file()
        if path.suffix == ".docx":
            original = next(Path(entry["成果路径"]) for entry in result["文件"] if entry["文件种类"] == item["文件种类"])
            assert path.read_bytes() == original.read_bytes()
            assert "_更新版.docx" in path.name
    first = export_verified_artifact(result["文件"][0]["成果路径"], tmp_path / "重复导出", "成果.docx")
    second = export_verified_artifact(result["文件"][0]["成果路径"], tmp_path / "重复导出", "成果.docx")
    assert first.name == "成果.docx"
    assert second.name == "成果 (1).docx"


def test_demo_runner_reuses_agent_bound_run_and_candidate(store, orchestrator, monkeypatch, tmp_path):
    install_client(monkeypatch, store, orchestrator)
    run = orchestrator.start(RunCreate(deal_id="agent-bound", package_version="0.1.0"))
    candidate = orchestrator.new_candidate(run["run_id"])
    index = generate_simple_demo(tmp_path / "demo", seed=20261229)
    case = index["cases"][0]
    result = run_demo_case(
        case["directory"], "http://local-test", result_directory=tmp_path / "results",
        run_id=run["run_id"], candidate_id=candidate["candidate_id"],
    )
    assert result["运行ID"] == run["run_id"]
    assert result["候选版本ID"] == candidate["candidate_id"]
    assert result["总体状态"] == "全部完成"
