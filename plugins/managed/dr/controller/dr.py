from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import secrets
import sys
from typing import Any

import httpx

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = PLUGIN_ROOT / "source"
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))


def call(method: str, path: str, **kwargs):
    base = os.environ.get("DR_CONTROLLER_URL", "http://127.0.0.1:8765")
    headers = kwargs.pop("headers", {})
    token = os.environ.get("DR_API_TOKEN")
    if token:
        headers["X-DR-Token"] = token
    with httpx.Client(base_url=base, headers=headers, timeout=30, trust_env=False) as client:
        response = client.request(method, path, **kwargs)
    if response.is_error:
        raise RuntimeError(f"{response.status_code}: {response.json().get('detail', response.text)}")
    return response.json() if response.content else None


def serve(host: str, port: int) -> None:
    database = Path.cwd() / ".dr" / "dr.db"
    database.parent.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("DR_DATABASE_URL", f"sqlite+pysqlite:///{database}")
    import uvicorn

    uvicorn.run("main:app", app_dir=str(PLUGIN_ROOT / "controller"), host=host, port=port)


def local_worker(args) -> dict[str, Any] | None:
    from dr_controller.local_worker import LocalControllerClient, LocalWordWorker, default_worker_id

    base = os.environ.get("DR_CONTROLLER_URL", "http://127.0.0.1:8765")
    client = LocalControllerClient(base, os.environ.get("DR_API_TOKEN"))
    worker = LocalWordWorker(
        client, args.run_id, args.worker_id or default_worker_id(), args.package_version,
        args.artifact_dir, args.open,
    )
    lease = worker.start()
    if not args.once:
        print(json.dumps({"worker": lease}, ensure_ascii=False), flush=True)
        worker.run_forever(args.poll_seconds)
        return None
    submission = worker.run_once()
    return {"worker": lease, "submission": submission}


def demo_data(args) -> dict[str, Any]:
    from dr_controller.synthetic_documents import generate_demo

    seed = args.seed if args.seed is not None else secrets.randbelow(2_000_000_000) + 1
    template_root = args.template_root
    if template_root is None and (Path.cwd() / "原材料").is_dir():
        template_root = str(Path.cwd() / "原材料")
    index = generate_demo(args.output, seed=seed, template_root=template_root)
    return {
        "演示目录": index["output"],
        "随机种子": index["seed"],
        "文件种类": index["families"],
        "案例": [
            {
                "案例": case["case_id"], "目录": case["directory"],
                "旧稿数量": case["document_count"], "待更新段落数": case["operation_count"],
                "段落数": case.get("paragraph_count"), "表格数": case.get("table_count"),
                "新数据预览": case["preview"], "新数据表": case["workbook"],
            }
            for case in index["cases"]
        ],
        "演示指南": index["guide"],
        "下一步": "请先在 Kimi Code 中查看新数据，再对所选案例执行 demo-refresh。",
    }


def demo_variant(args) -> dict[str, Any]:
    from dr_controller.full_templates import generate_update_variant

    seed = args.seed if args.seed is not None else secrets.randbelow(2_000_000_000) + 1
    result = generate_update_variant(args.case_directory, seed)
    return {
        "案例": result["case_id"], "目录": result["directory"], "随机种子": result["seed"],
        "旧稿数量": result["document_count"], "待更新段落数": result["operation_count"],
        "新数据预览": result["preview"], "新数据表": result["workbook"],
        "说明": "完整旧稿保持不变，本目录仅包含新生成的数据和更新任务。",
    }


def locate_edits(args) -> dict[str, Any]:
    from dr_controller.openxml_word import locate_range_edits

    edits = []
    for value in args.edit:
        if "=" not in value:
            raise ValueError("--edit 必须使用“旧值=新值”格式")
        old_value, new_value = value.split("=", 1)
        if not old_value.strip() or not new_value.strip():
            raise ValueError("--edit 的旧值和新值不能为空")
        edits.append({"old_value": old_value.strip(), "new_value": new_value.strip()})
    occurrence: str | int | None
    if args.occurrence is None or args.occurrence == "all":
        occurrence = args.occurrence
    elif args.occurrence.isdigit():
        occurrence = int(args.occurrence)
    else:
        raise ValueError("--occurrence 只能是 all 或从 1 开始的序号")
    return locate_range_edits(args.source, edits, occurrence)


def analyze_edits(args) -> dict[str, Any]:
    from dr_controller.related_updates import analyze_related_edits

    edits = []
    for value in args.edit:
        if "=" not in value:
            raise ValueError("--edit 必须使用“旧值=新值”格式")
        old_value, new_value = value.split("=", 1)
        if not old_value.strip() or not new_value.strip():
            raise ValueError("--edit 的旧值和新值不能为空")
        edits.append({"old_value": old_value.strip(), "new_value": new_value.strip()})
    return analyze_related_edits(args.source, edits)


def demo_refresh(args) -> dict[str, Any]:
    from dr_controller.demo_runner import _result_markdown, default_download_export_dir, export_demo_results, run_demo_case

    base = os.environ.get("DR_CONTROLLER_URL", "http://127.0.0.1:8765")
    result = run_demo_case(
        args.case_directory, base, os.environ.get("DR_API_TOKEN"), args.output_dir, args.open,
        lambda event: print(json.dumps(event, ensure_ascii=False), file=sys.stderr, flush=True),
        run_id=args.run_id,
        candidate_id=args.candidate_id,
    )
    if args.export or args.export_dir:
        export_dir = Path(args.export_dir).expanduser() if args.export_dir else default_download_export_dir(result["案例"])
        result = export_demo_results(result, export_dir)
        summary = Path(result["结果摘要"])
        summary.with_suffix(".json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        summary.write_text(_result_markdown(result), encoding="utf-8")
    return result


def export_artifact(args) -> dict[str, Any]:
    from dr_controller.demo_runner import default_download_export_dir, export_verified_artifact

    source = Path(args.path).expanduser().resolve()
    if args.export_dir:
        directory = Path(args.export_dir).expanduser()
    else:
        directory = default_download_export_dir("单文件更新")
    filename = args.name
    if filename is None:
        stem = source.stem
        if stem.endswith("_更新中"):
            stem = stem[: -len("_更新中")] + "_更新版"
        filename = stem + source.suffix
    target = export_verified_artifact(source, directory, filename)
    return {"已导出": True, "源成果": str(source), "导出路径": str(target)}


def validate_agent_output_command(args) -> dict[str, Any]:
    from dr_controller.agent_outputs import load_agent_output

    output = load_agent_output(args.path, args.require_families)
    return {
        "角色": output.role,
        "结论": output.verdict,
        "可继续": output.can_continue,
        "计算项": len(output.calculations),
        "操作数": len(output.operations),
        "问题数": len(output.issues),
        "覆盖率": output.coverage,
        "成果数": len(output.artifacts),
        "摘要": output.summary,
    }


def main() -> int:
    parser = argparse.ArgumentParser(prog="dr")
    sub = parser.add_subparsers(dest="command", required=True)
    start = sub.add_parser("start")
    start.add_argument("deal_id")
    start.add_argument("--package-version", default=os.environ.get("DR_PACKAGE_VERSION", "0.1.0"))
    for name in ("status", "resume", "cancel"):
        command = sub.add_parser(name)
        command.add_argument("run_id")
        if name == "cancel":
            command.add_argument("--actor", required=True)
            command.add_argument("--reason", required=True)
    validator = sub.add_parser("validate-agent-output")
    validator.add_argument("path")
    validator.add_argument("--require-families", action="store_true")
    server = sub.add_parser("serve")
    server.add_argument("--host", default="127.0.0.1")
    server.add_argument("--port", default=8765, type=int)
    worker = sub.add_parser("worker")
    worker.add_argument("run_id")
    worker.add_argument("--worker-id", default=os.environ.get("DR_WORKER_ID"))
    worker.add_argument("--package-version", default=os.environ.get("DR_PACKAGE_VERSION", "0.1.0"))
    worker.add_argument("--artifact-dir", default=os.environ.get("DR_ARTIFACT_DIR"))
    worker.add_argument("--poll-seconds", default=5, type=float)
    worker.add_argument("--once", action="store_true")
    worker.add_argument("--open", action="store_true")
    generator = sub.add_parser("demo-data")
    generator.add_argument("output", nargs="?", default="synthetic data/完整场景演示")
    generator.add_argument("--seed", type=int)
    generator.add_argument("--template-root", default=os.environ.get("DR_TEMPLATE_ROOT"))
    variant = sub.add_parser("demo-variant")
    variant.add_argument("case_directory")
    variant.add_argument("--seed", type=int)
    locator = sub.add_parser("locate-edits")
    locator.add_argument("source")
    locator.add_argument("--edit", action="append", required=True)
    locator.add_argument("--occurrence")
    analyzer = sub.add_parser("analyze-edits")
    analyzer.add_argument("source")
    analyzer.add_argument("--edit", action="append", required=True)
    demo = sub.add_parser("demo-refresh")
    demo.add_argument("case_directory")
    demo.add_argument("--output-dir", default=os.environ.get("DR_DEMO_RESULT_DIR"))
    demo.add_argument("--open", action="store_true")
    demo.add_argument("--export", action="store_true")
    demo.add_argument("--export-dir")
    demo.add_argument("--run-id")
    demo.add_argument("--candidate-id")
    exporter = sub.add_parser("export-artifact")
    exporter.add_argument("path")
    exporter.add_argument("--export-dir")
    exporter.add_argument("--name")
    opener = sub.add_parser("open")
    opener.add_argument("path")
    args = parser.parse_args()
    if args.command == "serve":
        serve(args.host, args.port)
        return 0
    if args.command == "validate-agent-output":
        result = validate_agent_output_command(args)
    elif args.command == "worker":
        result = local_worker(args)
    elif args.command == "demo-data":
        result = demo_data(args)
    elif args.command == "demo-variant":
        result = demo_variant(args)
    elif args.command == "locate-edits":
        result = locate_edits(args)
    elif args.command == "analyze-edits":
        result = analyze_edits(args)
    elif args.command == "demo-refresh":
        result = demo_refresh(args)
    elif args.command == "export-artifact":
        result = export_artifact(args)
    elif args.command == "open":
        from dr_controller.openxml_word import open_in_word

        open_in_word(args.path)
        result = {"open_requested": True, "path": str(Path(args.path).expanduser().resolve())}
    elif args.command == "start":
        result = call("POST", "/runs", json={"deal_id": args.deal_id, "package_version": args.package_version})
    elif args.command == "status":
        result = call("GET", f"/runs/{args.run_id}")
    elif args.command == "resume":
        result = call("POST", f"/runs/{args.run_id}/reconcile")
        if result.get("can_resume"):
            result["resume"] = call("POST", f"/runs/{args.run_id}/resume")
    else:
        run = call("GET", f"/runs/{args.run_id}")
        result = call("POST", f"/runs/{args.run_id}/cancel", json={
            "expected_revision": run["state_revision"], "actor": args.actor,
            "reason": args.reason, "idempotency_key": f"cli-cancel:{args.run_id}",
        })
    if result is not None:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, httpx.HTTPError, OSError, ValueError) as exc:
        print(json.dumps({"错误": str(exc)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)
