from decimal import Decimal

from dr_controller.critics import CriticLead, ExecutionCritic
from dr_controller.documents import sha256_file
from dr_controller.domain import RunStage
from helpers import make_docx


def test_execution_critic_accepts_native_revisions_and_updating_name(tmp_path):
    path = make_docx(tmp_path / "draft_更新中.docx", insertions=["新内容"], comments=1)
    report = ExecutionCritic().review("run", "candidate", path, sha256_file(path), existing_comments=1, existing_revisions=0, open_accuracy_issues=1)
    assert report.verdict == "ACCEPT"


def test_execution_critic_rejects_missing_revision_mode(tmp_path):
    path = make_docx(tmp_path / "draft_更新中.docx", insertions=["新内容"], track_changes=False)
    report = ExecutionCritic().review("run", "candidate", path, sha256_file(path), open_accuracy_issues=1)
    assert report.verdict == "REVISE"
    assert any("修订模式" in finding["title"] for finding in report.findings)


def test_all_four_critics_are_covered(store, run, tmp_path):
    candidate = store.create_candidate(run["run_id"], run["state_revision"], "critic-candidate")
    artifact_path = make_docx(tmp_path / "artifact_更新中.docx", insertions=["新内容"])
    reports = CriticLead(store).review_all(
        run["run_id"], candidate["candidate_id"],
        operations=[], calculations=[("net", Decimal("1304.70"), Decimal("1304.70"), Decimal("0.01"))],
        artifact_path=artifact_path, expected_sha256=sha256_file(artifact_path),
    )
    assert {report.critic for report in reports} == {"DATA_EVIDENCE", "ROBUSTNESS", "EXECUTION", "RISK_CONTROLS"}
    assert all(report.verdict == "ACCEPT" for report in reports)
    for report in reports:
        store.add_critic_report(report)
    revision = store.get_run(run["run_id"])["state_revision"]
    for stage in (RunStage.APPLY, RunStage.GATE, RunStage.CRITIQUE):
        store.transition(run["run_id"], revision, "test", f"critic-stage:{stage}", stage=stage)
        revision += 1
    verdict = store.seal_critic_round(run["run_id"])
    assert verdict["verdict"] == "ACCEPT"
