import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from dr_controller.documents import DocxDocument
from dr_controller.domain import EditOperation
from dr_controller.openxml_word import OpenXmlWordEngine, locate_range_edits
from helpers import make_docx

ROOT = Path(__file__).resolve().parents[1]


def apply_operations(source, operations, tmp_path):
    return OpenXmlWordEngine(tmp_path / "artifacts").apply_batch(
        source, "chat-update", "candidate", [EditOperation.model_validate(item) for item in operations],
    )


def test_chat_edit_locates_nested_numbers_without_cross_matching(tmp_path):
    source = make_docx(tmp_path / "source.docx", paragraphs=["营业收入18.21亿元，其中8.21亿元为专项资金。"])
    result = locate_range_edits(source, [{"old_value": "8.21", "new_value": "9.28"}])
    assert result["status"] == "ready"
    assert len(result["operations"]) == 1
    target = result["operations"][0]["target"]
    _paragraph, index, start, end = target.split(":")
    text = "营业收入18.21亿元，其中8.21亿元为专项资金。"
    standalone = text.index("8.21", text.index("其中"))
    assert (index, start, end) == ("1", str(standalone), str(standalone + 4))
    updated = apply_operations(source, result["operations"], tmp_path)
    assert DocxDocument(updated.path).paragraph_texts()[0] == "营业收入18.21亿元，其中9.28亿元为专项资金。"


def test_chat_edit_reports_multiple_occurrences_and_supports_selection(tmp_path):
    source = make_docx(tmp_path / "multiple.docx", paragraphs=["测试值为100。", "另一个测试值为100。"])
    ambiguous = locate_range_edits(source, [{"old_value": "100", "new_value": "200"}])
    assert ambiguous["status"] == "needs_selection"
    assert ambiguous["requires_selection"] is True
    assert len(ambiguous["matches"]) == 2
    assert ambiguous["operations"] == []
    selected = locate_range_edits(source, [{"old_value": "100", "new_value": "200"}], occurrence=2)
    assert selected["status"] == "ready"
    assert len(selected["operations"]) == 1
    assert selected["operations"][0]["target"].startswith("paragraph:2:")
    all_matches = locate_range_edits(source, [{"old_value": "100", "new_value": "200"}], occurrence="all")
    updated = apply_operations(source, all_matches["operations"], tmp_path)
    assert DocxDocument(updated.path).paragraph_texts() == ["测试值为200。", "另一个测试值为200。"]


def test_chat_edit_keeps_unique_matches_pending_when_another_edit_is_ambiguous(tmp_path):
    source = make_docx(tmp_path / "mixed.docx", paragraphs=["营业收入1.00万元，托管银行为泓安银行股份有限公司。", "补充说明：营业收入1.00万元。"])
    result = locate_range_edits(
        source,
        [{"old_value": "1.00万元", "new_value": "2.00万元"}, {"old_value": "泓安银行股份有限公司", "new_value": "辰联合银行股份有限公司"}],
    )
    assert result["status"] == "needs_selection"
    assert len(result["matches"]) == 3
    assert len(result["operations"]) == 1
    assert result["operations"][0]["old_value"] == "泓安银行股份有限公司"


def test_chat_edit_rejects_missing_values_and_overlapping_ranges(tmp_path):
    missing = make_docx(tmp_path / "missing.docx", paragraphs=["原文"])
    result = locate_range_edits(missing, [{"old_value": "不存在", "new_value": "新值"}])
    assert result["status"] == "error"
    assert result["errors"][0]["error"] == "旧值未找到"
    overlapping = make_docx(tmp_path / "overlap.docx", paragraphs=["华福证券有限责任公司"])
    with pytest.raises(ValueError, match="编辑范围重叠"):
        locate_range_edits(
            overlapping,
            [{"old_value": "华福证券", "new_value": "澄远证券"}, {"old_value": "华福", "new_value": "澄远"}],
            occurrence="all",
        )


def test_locate_edits_cli_returns_chinese_json(tmp_path):
    source = make_docx(tmp_path / "cli.docx", paragraphs=["营业收入1.00万元。"])
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "source")
    process = subprocess.run(
        [sys.executable, str(ROOT / "controller" / "dr.py"), "locate-edits", str(source), "--edit", "1.00万元=2.00万元"],
        cwd=ROOT, env=env, text=True, capture_output=True, timeout=30,
    )
    assert process.returncode == 0, process.stderr
    result = json.loads(process.stdout)
    assert result["status"] == "ready"
    assert result["operations"][0]["operation"] == "range_update"


def test_export_artifact_cli_uses_user_facing_updated_name(tmp_path):
    source = make_docx(tmp_path / "export-source.docx", paragraphs=["营业收入1.00万元。"])
    located = locate_range_edits(source, [{"old_value": "1.00万元", "new_value": "2.00万元"}])
    result = apply_operations(source, located["operations"], tmp_path)
    export_dir = tmp_path / "导出成果"
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "source")
    process = subprocess.run(
        [sys.executable, str(ROOT / "controller" / "dr.py"), "export-artifact", result.path, "--export-dir", str(export_dir)],
        cwd=ROOT, env=env, text=True, capture_output=True, timeout=30,
    )
    assert process.returncode == 0, process.stderr
    payload = json.loads(process.stdout)
    exported = Path(payload["导出路径"])
    assert exported.is_file()
    assert exported.name == "export-source_更新版.docx"
    assert exported.read_bytes() == Path(result.path).read_bytes()
