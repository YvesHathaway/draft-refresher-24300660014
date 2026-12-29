from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable

from .local_worker import LocalControllerClient, LocalWordWorker, default_worker_id
from .openxml_word import sha256_file
from .synthetic_documents import validate_synthetic_docx

Progress = Callable[[dict[str, Any]], None]


def _result_markdown(result: dict[str, Any]) -> str:
    lines = [
        f"# {result['案例']}：整套材料更新结果", "",
        f"> {result['数据说明']}", "",
        f"- 运行 ID：`{result['运行ID']}`",
        f"- 候选版本：`{result['候选版本ID']}`",
        f"- 总体状态：**{result['总体状态']}**",
        f"- 文件数量：{len(result['文件'])}", "",
        "| 文件种类 | 状态 | 修订数量 | 更新成果 | 错误 |",
        "|---|---|---:|---|---|",
    ]
    for item in result["文件"]:
        lines.append(f"| {item['文件种类']} | {item['状态']} | {item.get('修订数量', 0)} | {item.get('成果路径', '')} | {item.get('错误', '')} |")
    lines.extend(["", "原始旧稿保持不变。成果路径指向本机文件，可在 Kimi Code 中要求逐份或全部打开。", ""])
    return "\n".join(lines)


def run_demo_case(
    case_directory: str | Path,
    base_url: str,
    token: str | None = None,
    result_directory: str | Path | None = None,
    open_artifacts: bool = False,
    progress: Progress | None = None,
) -> dict[str, Any]:
    directory = Path(case_directory).expanduser().resolve()
    manifest_path = directory / "演示任务.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"找不到演示任务文件：{manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not manifest.get("notice") or "虚构" not in manifest["notice"]:
        raise ValueError("整套材料演示只接受明确标注为虚构数据的案例")
    output = Path(result_directory).expanduser().resolve() if result_directory else directory / "更新成果"
    output.mkdir(parents=True, exist_ok=True)
    artifact_root = output / "artifacts"
    client = LocalControllerClient(base_url, token)
    run = client.request("POST", "runs", {
        "deal_id": f"synthetic-{manifest['case_id']}-{manifest['seed']}",
        "package_version": "0.1.0",
    })
    run_id = run["run_id"]
    candidate = client.request("POST", f"runs/{run_id}/candidates")
    candidate_id = candidate["candidate_id"]
    worker = LocalWordWorker(
        client, run_id, default_worker_id() + ":demo", "0.1.0", artifact_root, open_artifacts,
    )
    worker.start()
    result: dict[str, Any] = {
        "案例": manifest["case_id"],
        "项目": manifest["title"],
        "运行ID": run_id,
        "候选版本ID": candidate_id,
        "数据说明": manifest["notice"],
        "新数据预览": str(directory / manifest["new_data_preview"]),
        "新数据表": str(directory / manifest["new_data_workbook"]),
        "文件": [],
        "总体状态": "执行中",
    }
    documents = manifest["documents"]
    for index, document in enumerate(documents, 1):
        family = document["family"]
        source = (directory / document["source"]).resolve()
        if progress:
            progress({"步骤": "开始处理", "序号": index, "总数": len(documents), "文件种类": family})
        item: dict[str, Any] = {"文件种类": family, "旧稿路径": str(source), "状态": "执行中"}
        result["文件"].append(item)
        try:
            if not source.is_file():
                raise FileNotFoundError(f"找不到旧稿：{source}")
            validation_errors = validate_synthetic_docx(source)
            if validation_errors:
                raise ValueError("旧稿去敏检查未通过：" + "；".join(validation_errors))
            if not document["operations"]:
                raise ValueError("该文件没有可执行的更新操作")
            original_sha256 = sha256_file(source)
            identity = hashlib.sha256(json.dumps({
                "run_id": run_id, "candidate_id": candidate_id, "family": family,
                "operations": [item["idempotency_key"] for item in document["operations"]],
            }, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
            assigned = client.request("POST", f"runs/{run_id}/submissions", {
                "source_path": str(source), "operations": document["operations"],
            }, {
                "candidate_id": candidate_id, "role": family,
                "idempotency_key": f"demo:{identity}",
            })
            completed = worker.run_once()
            if completed is None:
                raise RuntimeError("worker 没有领取到演示任务")
            item["任务ID"] = assigned["submission_id"]
            item["状态"] = "已完成" if completed["status"] == "VERIFIED" else "失败"
            item["修订数量"] = completed["result"].get("revision_count", 0)
            item["成果路径"] = completed["result"].get("path", "")
            item["产物ID"] = completed["result"].get("artifact_id", "")
            item["产物状态"] = completed["result"].get("artifact_state", "")
            item["打开请求已发送"] = completed["result"].get("display_requested")
            item["打开错误"] = completed["result"].get("display_error", "")
            if completed["status"] != "VERIFIED":
                item["错误"] = completed["result"].get("worker_error", "未知执行错误")
            if sha256_file(source) != original_sha256:
                raise ValueError("原始旧稿哈希发生变化")
        except Exception as exc:
            item["状态"] = "失败"
            item["错误"] = str(exc)
        if progress:
            progress({
                "步骤": "处理结束", "序号": index, "总数": len(documents),
                "文件种类": family, "状态": item["状态"],
                "修订数量": item.get("修订数量", 0), "错误": item.get("错误", ""),
            })
    failures = [item for item in result["文件"] if item["状态"] != "已完成"]
    result["总体状态"] = "全部完成" if not failures else "部分完成"
    result["失败数量"] = len(failures)
    result["结果目录"] = str(output)
    json_path = output / f"{manifest['case_id']}_刷稿结果.json"
    markdown_path = output / f"{manifest['case_id']}_刷稿结果.md"
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    markdown_path.write_text(_result_markdown(result), encoding="utf-8")
    result["结果摘要"] = str(markdown_path)
    if progress:
        progress({"步骤": "整套材料处理完成", "状态": result["总体状态"], "失败数量": len(failures), "结果摘要": str(markdown_path)})
    return result
