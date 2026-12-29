import json
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZipFile

from openpyxl import load_workbook

from dr_controller.domain import EditOperation
from dr_controller.full_templates import FullTemplateSanitizer, generate_update_variant
from dr_controller.openxml_word import OpenXmlWordEngine
from dr_controller.synthetic_data import generate_case_data
from dr_controller.synthetic_documents import (
    TEMPLATE_PATTERNS,
    create_old_documents,
    generate_demo,
)

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def make_templates(tmp_path):
    case = generate_case_data("模板源", 999, "供水收费收益权")
    directory = tmp_path / "templates"
    documents = create_old_documents(case, directory)
    result = {}
    for document in documents:
        family = document["family"]
        target = directory / TEMPLATE_PATTERNS[family].replace("*", "合成")
        document["path"].rename(target)
        result[family] = target
    return result


def test_full_mode_preserves_template_structure_and_updates_by_paragraph(tmp_path):
    templates = make_templates(tmp_path)
    index = generate_demo(tmp_path / "output", seed=20261229, template_root=tmp_path / "templates")
    assert index["template_mode"] == "完整历史结构去敏"
    for case in index["cases"]:
        directory = Path(case["directory"])
        manifest = json.loads((directory / "演示任务.json").read_text(encoding="utf-8"))
        assert manifest["schema_version"] == 2
        assert (directory / "新数据" / "可复用基线.json").is_file()
        assert case["table_count"] > 0
        assert case["operation_count"] > 0
        for document in manifest["documents"]:
            assert all(operation["operation"] == "range_update" for operation in document["operations"])
            assert all(len(operation["target"].split(":")) == 4 for operation in document["operations"])
        first = manifest["documents"][0]
        source = directory / first["source"]
        with ZipFile(source) as archive:
            source_root = ET.fromstring(archive.read("word/document.xml"))
        with ZipFile(templates["计划说明书"]) as archive:
            template_root = ET.fromstring(archive.read("word/document.xml"))
        assert len(list(source_root.iter(W + "p"))) == len(list(template_root.iter(W + "p"))) + 1
        assert len(list(source_root.iter(W + "tbl"))) == len(list(template_root.iter(W + "tbl")))

        result = OpenXmlWordEngine(tmp_path / "updated" / case["case_id"]).apply_batch(
            source, "full-test", case["case_id"],
            [EditOperation.model_validate(item) for item in first["operations"]],
        )
        with ZipFile(result.path) as archive:
            updated_root = ET.fromstring(archive.read("word/document.xml"))
        paragraphs = list(updated_root.iter(W + "p"))
        source_paragraphs = list(source_root.iter(W + "p"))
        operations_by_paragraph = {}
        for operation in first["operations"]:
            _paragraph, index, start, end = operation["target"].split(":")
            operations_by_paragraph.setdefault(int(index), []).append(operation)
        for index, operations in operations_by_paragraph.items():
            original = "".join(node.text or "" for node in source_paragraphs[index - 1].iter(W + "t"))
            expected = []
            cursor = 0
            for operation in sorted(operations, key=lambda item: int(item["target"].split(":")[2])):
                start = int(operation["target"].split(":")[2])
                end = int(operation["target"].split(":")[3])
                assert original[start:end] == operation["old_value"]
                expected.append(original[cursor:start])
                expected.append(operation["new_value"])
                cursor = end
            expected.append(original[cursor:])
            actual = "".join(node.text or "" for node in paragraphs[index - 1].iter(W + "t"))
            assert actual == "".join(expected)


def test_full_mode_requires_all_five_templates(tmp_path):
    try:
        generate_demo(tmp_path / "output", template_root=tmp_path)
    except FileNotFoundError as exc:
        assert "完整场景需要真实历史模板" in str(exc)
    else:
        raise AssertionError("missing templates should be rejected")


def test_existing_full_documents_can_receive_a_new_data_variant(tmp_path):
    make_templates(tmp_path)
    index = generate_demo(tmp_path / "output", seed=20261229, template_root=tmp_path / "templates")
    source_case = index["cases"][0]
    source_manifest = json.loads(Path(source_case["manifest"]).read_text(encoding="utf-8"))

    variant = generate_update_variant(source_case["directory"], 998877)
    assert variant["seed"] == 998877
    assert Path(variant["preview"]).is_file()
    workbook = load_workbook(variant["workbook"], read_only=True)
    assert "完整更新映射" in workbook.sheetnames
    manifest = json.loads(Path(variant["manifest"]).read_text(encoding="utf-8"))
    assert manifest["variant_of"] == "案例A"
    assert all(document["source"].startswith("../旧稿/") for document in manifest["documents"])
    assert all(operation["operation"] == "range_update" for document in manifest["documents"] for operation in document["operations"])
    assert json.loads(Path(source_case["manifest"]).read_text(encoding="utf-8")) == source_manifest


def test_asset_service_full_names_and_abbreviations_are_paired():
    paragraphs = [
        "项城市国控水务发展有限公司（以下简称“国控水务”）作为资产服务机构1",
        "项城市国控自来水有限公司（以下简称“国控自来水”）作为资产服务机构2",
        "项城市国控产业发展有限公司（以下简称“项城国控产发”）作为原始权益人",
        "华福证券有限责任公司（以下简称“华福资管”）作为计划管理人",
    ]
    sanitizer = FullTemplateSanitizer(generate_case_data("案例A", 20261229, "供水收费收益权"), paragraphs)

    assert sanitizer.sanitize_text("国控水务") == "云汀承樾水务"
    assert sanitizer.sanitize_text("国控水务发展公司") == "云汀承樾水务发展公司"
    assert sanitizer.sanitize_text("国控自来水") == "云汀承樾自来水"
    assert sanitizer.sanitize_text("项城市国控水务发展有限公司") == "云汀承樾水务发展有限公司"
    assert sanitizer.sanitize_text("项城市国控自来水有限公司") == "云汀承樾自来水有限公司"
    assert sanitizer.sanitize_text("项城国控产发") == "云汀承樾"
    assert sanitizer.sanitize_text("项城市国控产业发展有限公司") == "云汀承樾产业发展有限公司"
    assert sanitizer.sanitize_text("华福证券2022年经营情况稳定") == "屿辰证券2023年经营情况稳定"
    assert sanitizer.sanitize_text("华福资管") == "屿辰资管"
