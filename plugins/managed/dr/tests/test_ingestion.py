from openpyxl import Workbook

from dr_controller.documents import DocxDocument, StatementMapping, map_statement_to_word
from dr_controller.domain import Amount, Comparison, Fact, IssueSeverity, PeriodKind, Scope, Unit
from dr_controller.ingestion import ConflictService, SourceIngestor, SourceManifest
from helpers import make_docx


def test_docx_metadata_and_native_revisions(tmp_path):
    path = make_docx(tmp_path / "sample.docx", paragraphs=["计划说明书"], insertions=["新增内容"], comments=2)
    metadata = DocxDocument(path).metadata()
    assert metadata["insertions"] == 1
    assert metadata["comments"] == 2
    assert metadata["track_changes"]
    assert metadata["application"] == "Microsoft Office Word"


def test_statement_mapping_validates_prior_period_and_builds_column(tmp_path):
    workbook_path = tmp_path / "source.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "资产表（单体）"
    sheet.append(["项目", "附注", "2026年3月末", "2025年末"])
    sheet.append(["货币资金", None, 12856121.46, 16255774.90])
    sheet.append(["应收账款", None, 1379222.14, 1401135.52])
    workbook.save(workbook_path)
    document = DocxDocument(make_docx(tmp_path / "draft.docx", tables=[
        [["项目", "2025年末", "2024年末", "2023年末"], ["货币资金", "1,625.58", "1,543.66", "1,270.28"], ["应收账款", "140.11", "244.00", "245.65"]],
    ]))
    mapping = StatementMapping(word_table_index=0, source_sheets=["资产表（单体）"], current_column="C", prior_column="D", period_label="2026年3月末")
    result = map_statement_to_word(workbook_path, document, mapping, "run", "candidate")
    assert result.prior_matches == 2
    assert result.mismatches == []
    assert result.q1_numeric_cells == 2
    assert result.operation is not None
    assert result.operation.new_value == ["2026年3月末", "1285.61", "137.92"]
    assert result.operation.target == "table:1:column:2"


def test_source_ingestion_and_conflict_alert(tmp_path, store, run):
    source_path = tmp_path / "source.xlsx"
    workbook = Workbook()
    workbook.save(source_path)
    manifest = SourceManifest(deal_id=run["deal_id"], document_type="财务报表", entity="issuer", scope="合并", period="2026Q1", unit="元", local_reference=str(source_path))
    ingestor = SourceIngestor(store)
    first = ingestor.ingest_for_run(run["run_id"], manifest)
    second = ingestor.ingest_for_run(run["run_id"], manifest)
    assert first["source_version_id"] == second["source_version_id"]
    left = Fact(metric="营业收入", entity="issuer", scope=Scope.CONSOLIDATED, period="2026Q1", period_kind=PeriodKind.YTD, amount=Amount(value="1", unit=Unit.WAN_YUAN), source_version_id=first["source_version_id"], source_location="A1")
    right = left.model_copy(update={"amount": Amount(value="2", unit=Unit.WAN_YUAN), "source_version_id": second["source_version_id"], "source_location": "B1"})
    result = ConflictService(store).compare_and_record(run["run_id"], left, right, ["fact:revenue"])
    assert result == Comparison.CONFLICT
    issues = store.list_issues(run["run_id"])
    assert issues[0]["severity"] == IssueSeverity.BLOCKING.value
    assert issues[0]["dependents"] == ["fact:revenue"]
