from decimal import Decimal
from difflib import SequenceMatcher
from pathlib import Path

import pytest

from dr_controller.documents import DocxDocument, map_statement_to_word
from dr_controller.generators import DocumentGenerator, DocumentUpdateSpec, GeneratorLead
from dr_controller.replays import dayu_definition_changes, scan_residual_terms, workbook_for_table, xiangcheng_statement_mappings, xiangcheng_workbooks
from helpers import make_docx

RAW = Path(__file__).resolve().parents[4] / "原材料"
pytestmark = pytest.mark.skipif(not RAW.exists(), reason="Local reviewed deal documents are unavailable")


def test_xiangcheng_statement_replay_matches_validated_baseline(store, run):
    workbooks = xiangcheng_workbooks(RAW)
    document = DocxDocument(RAW / "2-1 华福-项城国控产发资产支持专项计划说明书-修改稿.docx")
    prior_matches = 0
    mismatches = []
    q1_cells = 0
    operations = []
    for mapping in xiangcheng_statement_mappings():
        workbook = workbook_for_table(workbooks, mapping.word_table_index)
        result = map_statement_to_word(workbook, document, mapping, run["run_id"], "candidate")
        prior_matches += result.prior_matches
        mismatches.extend(result.mismatches)
        q1_cells += result.q1_numeric_cells
        if result.operation:
            operations.append(result.operation)
    assert prior_matches == 207
    assert mismatches == []
    assert q1_cells == 231
    assert len(operations) == 12


def test_xiangcheng_generator_routes_all_three_source_workbooks(store, run):
    candidate = store.create_candidate(run["run_id"], run["state_revision"], "xiangcheng-replay-candidate")
    document_path = RAW / "2-1 华福-项城国控产发资产支持专项计划说明书-修改稿.docx"
    workbooks = xiangcheng_workbooks(RAW)
    specs = []
    for key in ("group", "water", "tap_water"):
        mappings = [mapping for mapping in xiangcheng_statement_mappings() if workbook_for_table(workbooks, mapping.word_table_index) == workbooks[key]]
        specs.append(DocumentUpdateSpec(family="计划说明书", document_path=str(document_path), workbook_path=str(workbooks[key]), statements=mappings))
    result = GeneratorLead(store).generate(run["run_id"], candidate["candidate_id"], specs)
    assert len(result.operations) == 12
    assert len(result.submissions) == 3
    assert result.issues == []


def test_dayu_native_revision_counts_and_clean_versions():
    cases = [
        ("标准条款", 58, 41),
        ("资金监管协议", 142, 23),
        ("托管协议", 73, 39),
    ]
    for family, insertions, deletions in cases:
        revised = DocxDocument(RAW / f"华福-大禹产投集团资产支持专项计划{family}-修订版.docx")
        clean = DocxDocument(RAW / f"华福-大禹产投集团资产支持专项计划{family}-清洁版.docx")
        metadata = revised.metadata()
        assert metadata["insertions"] == insertions
        assert metadata["deletions"] == deletions
        revised_text = [text for text in revised.paragraph_texts() if text]
        clean_text = [text for text in clean.paragraph_texts() if text]
        assert SequenceMatcher(None, revised_text, clean_text, autojunk=False).ratio() > 0.99


def test_dayu_definition_generation_replay(store, run):
    candidate = store.create_candidate(run["run_id"], run["state_revision"], "dayu-definition-replay")
    revised_path = RAW / "华福-大禹产投集团资产支持专项计划标准条款-修订版.docx"
    changes = dayu_definition_changes()
    spec = DocumentUpdateSpec(family="标准条款", document_path=str(revised_path), definitions=changes)
    result = DocumentGenerator(store).generate(run["run_id"], candidate["candidate_id"], spec)
    assert len(result.operations) == 11
    revised_text = "\n".join(DocxDocument(revised_path).paragraph_texts())
    for change in changes:
        assert change.new_text in revised_text


def test_dayu_cash_flow_formula_replay():
    document = DocxDocument(RAW / "3 华福-大禹产投集团资产支持专项计划说明书-发行稿-修订版.docx")
    for index in range(len(document.tables)):
        rows = document.table_rows(index)
        if not rows or len(rows[0]) < 8:
            continue
        if rows[0][0] == "兑付日" and rows[0][1] == "正常情景下现金流流入":
            values = [Decimal(cell.replace(",", "")) for cell in rows[1][1:4]]
            interest = Decimal(rows[1][5].replace(",", ""))
            coverage = Decimal(rows[1][7].replace(",", ""))
            assert values[0] - values[1] == values[2]
            assert (values[2] / interest).quantize(Decimal("0.01")) == coverage
            return
    raise AssertionError("Normal-scenario cash-flow table not found")


def test_synthetic_new_issuer_remnant_detection(tmp_path):
    document = DocxDocument(make_docx(tmp_path / "new-issuer.docx", paragraphs=["新发行人计划说明书", "本段误留旧发行人名称"]))
    findings = scan_residual_terms(document, ["旧发行人名称"])
    assert len(findings) == 1
    assert findings[0]["term"] == "旧发行人名称"
