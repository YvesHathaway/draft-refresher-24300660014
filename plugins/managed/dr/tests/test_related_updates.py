import json
import os
from pathlib import Path
import subprocess
import sys

from dr_controller.documents import DocxDocument
from dr_controller.domain import EditOperation
from dr_controller.openxml_word import OpenXmlWordEngine
from dr_controller.related_updates import analyze_related_edits
from helpers import make_docx

ROOT = Path(__file__).resolve().parents[1]


def component_table(metric, values):
    return [
        ["年度", {"text": "2023年度", "gridSpan": 2}, {"text": "2024年度", "gridSpan": 2}, {"text": "2025年", "gridSpan": 2}],
        ["业务板块", metric, "占比", metric, "占比", metric, "占比"],
        ["保理", values[0], "100%", values[1], "100%", values[2], "100%"],
        ["合计", values[0], "100%", values[1], "100%", values[2], "100%"],
    ]


def make_related_docx(path):
    tables = [
        component_table("收入", ["100.00", "200.00", "1,000.00"]),
        component_table("成本", ["50.00", "120.00", "700.00"]),
        component_table("毛利率", ["50.00%", "40.00%", "30.00%"]),
        [
            ["科目", "2023年度", "2024年度", "2025年度"],
            ["主营业务收入", "100.00", "200.00", "1,000.00"],
            ["主营业务成本", "50.00", "120.00", "700.00"],
            ["营业利润", "30.00", "40.00", "50.00"],
            ["利润总额", "30.00", "40.00", "50.00"],
            ["净利润", "50.00", "60.00", "50.00"],
        ],
        [
            ["指标", "2023年度", "2024年度", "2025年度"],
            ["销售毛利率", "50.00%", "40.00%", "30.00%"],
            ["净利润率", "50.00%", "30.00%", "5.00%"],
            ["资产收益率", "5.00%", "6.00%", "5.00%"],
            ["净资产收益率", "6.00%", "7.00%", "6.00%"],
        ],
        [
            ["科目", "2023年度", "2024年度", "2025年度"],
            ["营业收入", "8,000.00", "8,500.00", "9,000.00"],
            ["营业成本", "800.00", "850.00", "900.00"],
            ["净利润", "500.00", "600.00", "700.00"],
        ],
        [
            ["指标", "2023年度", "2024年度", "2025年度"],
            ["营业毛利率", "90.00%", "90.00%", "90.00%"],
            ["净利润率", "6.25%", "7.06%", "7.78%"],
            ["净资产收益率", "8.00%", "8.00%", "8.00%"],
        ],
    ]
    paragraphs = [
        "原始权益人毛利率持续下滑。",
        "近三年，公司净利润率分别为50.00%、30.00%及5.00%，呈现下降的态势。",
        "2025年度部分项目落地，营收相对有所提高。",
        "总体而言，公司业务规模近年来有一定幅度下降。",
        "财务数据补充：营业收入1000万元。",
    ]
    return make_docx(path, paragraphs=paragraphs, tables=tables)


def test_numeric_variants_are_found_without_matching_percentages(tmp_path):
    source = make_docx(tmp_path / "numbers.docx", paragraphs=[
        "收入9,753.60万元，补充口径9753.6万元，比例9753.60%。",
    ])
    result = analyze_related_edits(source, [{"old_value": "9,753.60", "new_value": "10,728.96"}])
    assert len(result["直接更新"]) == 2
    assert {item["旧值"] for item in result["直接更新"]} == {"9,753.60", "9753.6"}
    assert result["可提交"] is False


def test_merged_headers_drive_related_updates_within_the_same_entity(tmp_path):
    source = make_related_docx(tmp_path / "related.docx")
    result = analyze_related_edits(source, [{"old_value": "1,000.00", "new_value": "1,100.00"}])
    assert result["错误"] == []
    assert len(result["直接更新"]) == 4
    derived = {(item["表格"], item["科目"]): item["新值"] for item in result["派生更新"]}
    assert derived == {
        (3, "保理毛利率"): "36.36%",
        (3, "合计毛利率"): "36.36%",
        (5, "销售毛利率"): "36.36%",
        (5, "净利润率"): "4.55%",
    }
    assert all(item["表格"] != 7 for item in result["派生更新"])
    assert len(result["待确认会计影响"]) == 5
    assert all(item["表格"] != 7 for item in result["待确认会计影响"])
    narrative = {(item["段落"], item["结论"]): item for item in result["中文表述检查"]}
    assert narrative[(1, "建议保留")]["原文"] == "毛利率持续下滑"
    assert narrative[(2, "建议修改")]["建议修改"] == "4.55%"
    assert (3, "建议保留") in narrative
    assert narrative[(4, "建议修改")]["建议修改"] == "报告期内有所波动，2025年度明显回升"


def test_confirmed_related_operations_create_native_word_revisions(tmp_path):
    source = make_related_docx(tmp_path / "apply.docx")
    before = DocxDocument(source).metadata()["sha256"]
    result = analyze_related_edits(source, [{"old_value": "1,000.00", "new_value": "1,100.00"}])
    operations = [item["操作"] for item in result["直接更新"] + result["派生更新"]]
    operations += [item["操作"] for item in result["中文表述检查"] if item["结论"] == "建议修改"]
    updated = OpenXmlWordEngine(tmp_path / "artifacts").apply_batch(
        source, "related-run", "candidate", [EditOperation.model_validate(item) for item in operations],
    )
    assert updated.failures == []
    assert updated.revision_count == len(operations) * 2
    assert DocxDocument(source).metadata()["sha256"] == before
    document = DocxDocument(updated.path)
    assert document.table_rows(2)[2][5] == "36.36%"
    assert document.table_rows(2)[3][5] == "36.36%"
    assert document.table_rows(4)[1][3] == "36.36%"
    assert document.table_rows(4)[2][3] == "4.55%"
    assert document.table_rows(6)[1][3] == "90.00%"
    texts = document.paragraph_texts()
    assert "4.55%" in texts[1]
    assert "报告期内有所波动，2025年度明显回升" in texts[3]


def test_total_is_recalculated_when_it_is_not_a_direct_match(tmp_path):
    table = component_table("收入", ["100.00", "200.00", "1,000.00"])
    table.insert(3, ["其他", "100.00", "100%", "100.00", "100%", "200.00", "100%"])
    table[4] = ["合计", "200.00", "100%", "300.00", "100%", "1,200.00", "100%"]
    source = make_docx(tmp_path / "total.docx", tables=[table])
    result = analyze_related_edits(source, [{"old_value": "1,000.00", "new_value": "1,100.00"}])
    totals = [item for item in result["派生更新"] if item["科目"] == "合计"]
    assert len(totals) == 1
    assert totals[0]["旧值"] == "1,200.00"
    assert totals[0]["新值"] == "1,300.00"


def test_analyze_edits_cli_is_read_only_and_returns_chinese_preview(tmp_path):
    source = make_docx(tmp_path / "cli.docx", paragraphs=["营业收入9,753.6万元。"])
    before = source.read_bytes()
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "source")
    process = subprocess.run(
        [sys.executable, str(ROOT / "controller" / "dr.py"), "analyze-edits", str(source), "--edit", "9,753.60=10,728.96"],
        cwd=ROOT, env=env, text=True, capture_output=True, timeout=30,
    )
    assert process.returncode == 0, process.stderr
    result = json.loads(process.stdout)
    assert result["状态"] == "待确认"
    assert result["直接更新"][0]["旧值"] == "9,753.6"
    assert result["可提交"] is False
    assert "确认门槛" in result
    assert source.read_bytes() == before
