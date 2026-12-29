import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from dr_controller.documents import DocxDocument
from dr_controller.domain import EditOperation
from dr_controller.openxml_word import OpenXmlWordEngine, inspect_docx, sha256_file
from helpers import make_docx


def operation(kind, target, new_value=None, old_value=None, key="operation-1"):
    return EditOperation(
        target=target, evidence="synthetic-source", operation=kind,
        new_value=new_value, old_value=old_value, idempotency_key=key,
    )


def test_native_revisions_preserve_source_comments_and_existing_revisions(tmp_path):
    source = make_docx(
        tmp_path / "source.docx",
        paragraphs=["营业收入为1.00万元", "删除我"],
        insertions=["已有修订"], comments=1,
    )
    original_hash = sha256_file(source)
    before = inspect_docx(source)
    engine = OpenXmlWordEngine(tmp_path / "artifacts")
    result = engine.apply_batch(source, "run-1", "candidate-1", [
        operation("replace", "1.00万元", "2.00万元", "1.00万元"),
        operation("delete", "删除我", key="operation-2"),
    ])

    assert sha256_file(source) == original_hash
    assert result.revision_count >= before["revision_count"] + 3
    assert result.comment_count == 1
    assert result.failures == []
    texts = DocxDocument(result.path).paragraph_texts()
    assert "营业收入为2.00万元" in texts
    assert "已有修订" in texts
    with ZipFile(result.path) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert "<w:del" in xml
    assert "<w:delText" in xml
    assert "<w:ins" in xml
    assert "2.00万元" in xml

    repeated = engine.apply_batch(source, "run-1", "candidate-1", [
        operation("replace", "1.00万元", "2.00万元", "1.00万元"),
        operation("delete", "删除我", key="operation-2"),
    ])
    assert repeated.path == result.path
    assert repeated.sha256 == result.sha256


def test_table_and_document_end_operations_create_revisions(tmp_path):
    source = make_docx(tmp_path / "table.docx", tables=[
        [["项目", "2025年度"], ["营业收入", "100.00"]],
    ])
    engine = OpenXmlWordEngine(tmp_path / "artifacts")
    result = engine.apply_batch(source, "run-1", "candidate-1", [
        operation("table_update_cell", "table:1:cell:2:2", "200.00", key="cell-1"),
        operation("table_insert_column", "table:1:column:2", ["2026年度", "200.00"], key="column-1"),
        operation("insert", "document:end", "新增说明", key="insert-1"),
    ])

    document = DocxDocument(result.path)
    assert document.table_rows(0) == [
        ["项目", "2026年度", "2025年度"],
        ["营业收入", "200.00", "200.00"],
    ]
    assert "新增说明" in document.paragraph_texts()
    assert result.revision_count >= 5
    with ZipFile(result.path) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
        settings = archive.read("word/settings.xml").decode("utf-8")
    assert "cellIns" in xml
    assert "trackRevisions" in settings


def test_replace_can_span_word_runs_and_preserves_unused_namespace(tmp_path):
    source = make_docx(tmp_path / "runs.docx", paragraphs=["营业收入为1.00万元"])
    with ZipFile(source) as archive:
        infos = archive.infolist()
        entries = {item.filename: archive.read(item) for item in infos if not item.is_dir()}
    xml = entries["word/document.xml"].decode("utf-8")
    xml = xml.replace(
        'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"',
        'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
        'xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml" mc:Ignorable="w14"',
    )
    xml = xml.replace(
        "<w:r><w:t>营业收入为1.00万元</w:t></w:r>",
        "<w:r><w:t>营业收入为1.</w:t></w:r><w:r><w:t>00万元</w:t></w:r>",
    )
    entries["word/document.xml"] = xml.encode("utf-8")
    with ZipFile(source, "w") as archive:
        for info in infos:
            if not info.is_dir():
                archive.writestr(info, entries[info.filename])

    result = OpenXmlWordEngine(tmp_path / "artifacts").apply_batch(
        source, "run-1", "candidate-1",
        [operation("replace", "1.00万元", "2.00万元", "1.00万元")],
    )
    assert "营业收入为2.00万元" in DocxDocument(result.path).paragraph_texts()
    with ZipFile(result.path) as archive:
        updated = archive.read("word/document.xml").decode("utf-8")
    assert 'xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml"' in updated
    assert 'mc:Ignorable="w14"' in updated


def test_missing_target_does_not_create_artifact_or_modify_source(tmp_path):
    source = make_docx(tmp_path / "source.docx", paragraphs=["原文"])
    original_hash = sha256_file(source)
    engine = OpenXmlWordEngine(tmp_path / "artifacts")
    with pytest.raises(ValueError, match="Target text not found"):
        engine.apply_batch(source, "run-1", "candidate-1", [
            operation("replace", "不存在", "新值", "不存在"),
        ])
    assert sha256_file(source) == original_hash
    assert not list((tmp_path / "artifacts").glob("content/**/*.docx"))


def test_idempotent_receipt_rejects_missing_artifact(tmp_path):
    source = make_docx(tmp_path / "source.docx", paragraphs=["旧值"])
    engine = OpenXmlWordEngine(tmp_path / "artifacts")
    operations = [operation("replace", "旧值", "新值", "旧值")]
    result = engine.apply_batch(source, "run-1", "candidate-1", operations)
    receipt = next((tmp_path / "artifacts").glob("batches/*/result.json"))
    saved = json.loads(receipt.read_text(encoding="utf-8"))
    assert saved["sha256"] == result.sha256
    Path(result.path).unlink()
    with pytest.raises(FileNotFoundError):
        engine.apply_batch(source, "run-1", "candidate-1", operations)


def test_paragraph_update_records_precise_native_revisions(tmp_path):
    source = make_docx(tmp_path / "paragraph.docx", paragraphs=["旧标题：营业收入1.00万元。", "第二段保持不变"])
    result = OpenXmlWordEngine(tmp_path / "artifacts").apply_batch(
        source, "run-1", "candidate-1", [operation(
            "paragraph_update", "paragraph:1", "新标题：营业收入2.00万元，已更新。",
            "旧标题：营业收入1.00万元。", key="paragraph-1",
        )],
    )
    texts = DocxDocument(result.path).paragraph_texts()
    assert texts[0] == "新标题：营业收入2.00万元，已更新。"
    assert texts[1] == "第二段保持不变"
    assert result.revision_count > 0
    with ZipFile(result.path) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert "<w:delText>旧</w:delText>" in xml
    assert "<w:t>新</w:t>" in xml
    assert "<w:delText>1.00</w:delText>" in xml
    assert "<w:t>2.00</w:t>" in xml


def test_range_updates_do_not_match_numbers_inside_other_numbers(tmp_path):
    old = "收入18.21亿元、8.21亿元和3.77亿元。"
    new = "收入20.58亿元、9.28亿元和4.26亿元。"
    source = make_docx(tmp_path / "ranges.docx", paragraphs=[old])
    spans = []
    spans = [
        (old.index("18.21"), old.index("18.21") + 5, "18.21", "20.58"),
        (old.index("、8.21") + 1, old.index("、8.21") + 5, "8.21", "9.28"),
        (old.index("3.77"), old.index("3.77") + 4, "3.77", "4.26"),
    ]
    operations = [
        operation(
            "range_update", f"paragraph:1:{start}:{end}", replacement,
            old_value=old_value, key=f"range-{old_value}",
        )
        for start, end, old_value, replacement in sorted(spans, reverse=True)
    ]
    result = OpenXmlWordEngine(tmp_path / "artifacts").apply_batch(
        source, "range-run", "range-candidate", operations,
    )
    texts = DocxDocument(result.path).paragraph_texts()
    assert texts[0] == new
    assert result.revision_count >= len(operations) * 2
    with ZipFile(result.path) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert "<w:ins" in xml and "<w:del" in xml
