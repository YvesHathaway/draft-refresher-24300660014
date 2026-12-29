import json
import xml.etree.ElementTree as ET
from decimal import Decimal
from pathlib import Path
from zipfile import ZipFile

from openpyxl import load_workbook

from dr_controller.documents import DocxDocument
from dr_controller.domain import EditOperation
from dr_controller.openxml_word import OpenXmlWordEngine, inspect_docx, sha256_file
from dr_controller.synthetic_data import FINANCIAL_METRICS, PARTICIPANT_ROLES, generate_case_data
from dr_controller.synthetic_documents import FAMILIES, generate_simple_demo, validate_synthetic_docx


def number(value):
    return Decimal(value.replace(",", "").replace("%", ""))


def test_case_data_is_reproducible_and_financially_consistent():
    first = generate_case_data("案例A", 20261229, "供水收费收益权")
    second = generate_case_data("案例A", 20261229, "供水收费收益权")
    assert first == second
    changed_roles = [
        role for role in PARTICIPANT_ROLES
        if first["old"]["participants"][role] != first["new"]["participants"][role]
    ]
    assert len(changed_roles) == 2
    assert first["old"]["participants"]["原始权益人"] == first["new"]["participants"]["原始权益人"]
    assert first["old"]["participants"]["计划管理人"] == first["new"]["participants"]["计划管理人"]
    for section in ("old", "new"):
        financials = first[section]["financials"]
        assert number(financials["资产总额"]) == number(financials["负债总额"]) + number(financials["所有者权益"])
        assert number(financials["资产负债率"]) == (number(financials["负债总额"]) / number(financials["资产总额"]) * 100).quantize(Decimal("0.01"))
    assert number(first["new"]["financials"]["营业收入"]) > number(first["old"]["financials"]["营业收入"])
    assert first["new"]["project"]["报告期间"].endswith("年度")
    assert first["old"]["project"]["报告期间"] != first["new"]["project"]["报告期间"]


def test_demo_generates_two_complete_desensitized_cases(tmp_path):
    index = generate_simple_demo(tmp_path, seed=20261229)
    assert index["families"] == FAMILIES
    assert len(index["cases"]) == 2
    assert index["cases"][0]["document_count"] == 5
    assert index["cases"][1]["document_count"] == 5
    assert index["cases"][0]["operation_count"] > 20
    assert index["cases"][1]["operation_count"] > 20
    for case in index["cases"]:
        directory = Path(case["directory"])
        preview = Path(case["preview"]).read_text(encoding="utf-8")
        assert "全部参与方名称、财务数据和项目数据均为随机生成的虚构信息" in preview
        assert "旧稿" in preview and "新数据" in preview
        workbook = load_workbook(case["workbook"], read_only=True)
        assert workbook.sheetnames == ["参与方", "财务数据", "项目数据", "使用说明"]
        for family in FAMILIES:
            path = directory / "旧稿" / f"{FAMILIES.index(family) + 1:02d}_{family}_旧稿.docx"
            assert path.is_file()
            assert validate_synthetic_docx(path) == []
            assert inspect_docx(path)["revision_count"] == 0
            text = "\n".join(DocxDocument(path).paragraph_texts())
            assert "虚构数据演示旧稿" in text
            assert all(marker not in text for marker in ("项城", "华福", "大禹"))
            with ZipFile(path) as archive:
                root = ET.fromstring(archive.read("word/document.xml"))
            namespace = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
            properties = root.find(".//w:r/w:rPr", namespace)
            assert [child.tag.rsplit("}", 1)[-1] for child in properties] == ["rFonts", "b", "bCs", "color", "sz", "szCs"]


def test_all_five_document_families_can_receive_generated_updates(tmp_path):
    index = generate_simple_demo(tmp_path, seed=20261229)
    case = index["cases"][0]
    directory = Path(case["directory"])
    manifest_path = Path(case["manifest"])
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    engine = OpenXmlWordEngine(tmp_path / "updated")
    for document in manifest["documents"]:
        source = directory / document["source"]
        original_hash = sha256_file(source)
        operations = [EditOperation.model_validate(item) for item in document["operations"]]
        assert operations
        result = engine.apply_batch(source, "demo-run", f"demo-{document['family']}", operations)
        assert result.failures == []
        assert result.revision_count >= len(operations)
        assert sha256_file(source) == original_hash
        updated_text = "\n".join(DocxDocument(result.path).paragraph_texts())
        for operation in operations:
            assert operation.new_value in updated_text
        assert "虚构数据演示更新版" in updated_text
