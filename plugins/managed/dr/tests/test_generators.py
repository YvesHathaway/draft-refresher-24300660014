from dr_controller.generators import DefinitionChange, DocumentUpdateSpec, GeneratorLead
from helpers import make_docx


def test_generator_routes_each_document_to_its_own_worker_submission(store, run, tmp_path):
    candidate = store.create_candidate(run["run_id"], run["state_revision"], "generator-candidate")
    plan_path = make_docx(tmp_path / "plan.docx", paragraphs=["旧定义"])
    terms_path = make_docx(tmp_path / "terms.docx", paragraphs=["另一条旧定义"])
    specs = [
        DocumentUpdateSpec(family="计划说明书", document_path=str(plan_path), definitions=[DefinitionChange(term="定义", old_text="旧定义", new_text="新定义", evidence="source:1")]),
        DocumentUpdateSpec(family="标准条款", document_path=str(terms_path), definitions=[DefinitionChange(term="另一条定义", old_text="另一条旧定义", new_text="另一条新定义", evidence="source:2")]),
    ]
    result = GeneratorLead(store).generate(run["run_id"], candidate["candidate_id"], specs)
    assert len(result.operations) == 2
    assert len(result.submissions) == 2
    by_family = {submission["role"]: submission for submission in result.submissions}
    assert by_family["计划说明书"]["payload"]["source_path"] == str(plan_path)
    assert by_family["标准条款"]["payload"]["source_path"] == str(terms_path)
    assert by_family["计划说明书"]["payload"]["operations"][0]["new_value"] == "新定义"
    assert by_family["标准条款"]["payload"]["operations"][0]["new_value"] == "另一条新定义"


def test_generator_failure_does_not_delete_other_document_operations(store, run, tmp_path):
    candidate = store.create_candidate(run["run_id"], run["state_revision"], "generator-failure-candidate")
    valid_path = make_docx(tmp_path / "valid.docx", paragraphs=["旧定义"])
    specs = [
        DocumentUpdateSpec(family="计划说明书", document_path=str(valid_path), definitions=[DefinitionChange(term="定义", old_text="旧定义", new_text="新定义", evidence="source:1")]),
        DocumentUpdateSpec(family="尽调报告", document_path=str(tmp_path / "missing.docx")),
    ]
    result = GeneratorLead(store).generate(run["run_id"], candidate["candidate_id"], specs)
    assert len(result.operations) == 1
    assert len(result.issues) == 1
    assert result.issues[0]["severity"] == "BLOCKING"
