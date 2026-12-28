from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable

from .documents import DocxDocument, sha256_file
from .domain import CriticReport, DomainError, EditOperation, Fact, IssueSeverity, IssueStatus, compare_facts
from .store import Store


def finding(severity: IssueSeverity, title: str, evidence: str) -> dict[str, Any]:
    return {"severity": severity.value, "title": title, "evidence": evidence}


class DataEvidenceCritic:
    def review(self, run_id: str, candidate_id: str, comparisons: Iterable[tuple[Fact, Fact]] = (), approved_aliases: frozenset[tuple[str, str]] = frozenset()) -> CriticReport:
        findings = []
        for left, right in comparisons:
            result = compare_facts(left, right, approved_aliases)
            if result.value == "CONFLICT":
                findings.append(finding(IssueSeverity.BLOCKING, "同口径数据冲突", f"{left.source_location} / {right.source_location}"))
            elif result.value == "ALIAS_CANDIDATE":
                findings.append(finding(IssueSeverity.MINOR, "科目别名待确认", f"{left.metric} / {right.metric}"))
        return CriticReport(run_id=run_id, candidate_id=candidate_id, critic="DATA_EVIDENCE", verdict="REVISE" if any(item["severity"] == "BLOCKING" for item in findings) else "ACCEPT", findings=findings)


class RobustnessCritic:
    def review(self, run_id: str, candidate_id: str, operations: Iterable[EditOperation] = (), calculations: Iterable[tuple[str, Decimal, Decimal, Decimal]] = ()) -> CriticReport:
        findings = []
        seen: set[str] = set()
        for operation in operations:
            if operation.idempotency_key in seen:
                findings.append(finding(IssueSeverity.BLOCKING, "重复编辑幂等键", operation.idempotency_key))
            seen.add(operation.idempotency_key)
            if not operation.evidence:
                findings.append(finding(IssueSeverity.BLOCKING, "编辑缺少证据", operation.target))
            if operation.operation == "replace" and operation.old_value == operation.new_value:
                findings.append(finding(IssueSeverity.MINOR, "编辑前后内容相同", operation.target))
        for name, actual, expected, tolerance in calculations:
            if abs(actual - expected) > tolerance:
                findings.append(finding(IssueSeverity.BLOCKING, f"计算校验失败：{name}", f"actual={actual}, expected={expected}, tolerance={tolerance}"))
        return CriticReport(run_id=run_id, candidate_id=candidate_id, critic="ROBUSTNESS", verdict="REVISE" if any(item["severity"] == "BLOCKING" for item in findings) else "ACCEPT", findings=findings)


class ExecutionCritic:
    def review(self, run_id: str, candidate_id: str, artifact_path: str | Path, expected_sha256: str, existing_comments: int = 0, existing_revisions: int = 0, expect_new_revisions: bool = True, open_accuracy_issues: int = 0, final_requested: bool = False) -> CriticReport:
        findings = []
        path = Path(artifact_path)
        if not path.is_file():
            return CriticReport(run_id=run_id, candidate_id=candidate_id, critic="EXECUTION", verdict="REVISE", findings=[finding(IssueSeverity.BLOCKING, "成果文件不存在", str(path))])
        actual_hash = sha256_file(path)
        if actual_hash != expected_sha256:
            findings.append(finding(IssueSeverity.BLOCKING, "成果哈希不一致", actual_hash))
        document = DocxDocument(path)
        metadata = document.metadata()
        application = (metadata["application"] or "").lower()
        if "wps" in application:
            findings.append(finding(IssueSeverity.BLOCKING, "禁止使用 WPS 处理文档", metadata["application"]))
        if metadata["comments"] != existing_comments:
            findings.append(finding(IssueSeverity.BLOCKING, "既有批注未保留", f"expected={existing_comments}, actual={metadata['comments']}"))
        revision_count = metadata["insertions"] + metadata["deletions"]
        if revision_count < existing_revisions:
            findings.append(finding(IssueSeverity.BLOCKING, "既有修订丢失", f"expected>={existing_revisions}, actual={revision_count}"))
        if expect_new_revisions and not metadata["track_changes"]:
            findings.append(finding(IssueSeverity.BLOCKING, "未启用 Word 修订模式", str(path)))
        if expect_new_revisions and revision_count <= existing_revisions:
            findings.append(finding(IssueSeverity.BLOCKING, "未检测到新的原生修订", f"before={existing_revisions}, after={revision_count}"))
        updating = path.stem.endswith("_更新中")
        if open_accuracy_issues > 0 and not updating:
            findings.append(finding(IssueSeverity.BLOCKING, "未决成果缺少更新中标识", path.name))
        if final_requested and updating:
            findings.append(finding(IssueSeverity.MAJOR, "最终成果仍带更新中标识", path.name))
        return CriticReport(run_id=run_id, candidate_id=candidate_id, critic="EXECUTION", verdict="REVISE" if any(item["severity"] in {"BLOCKING", "MAJOR"} for item in findings) else "ACCEPT", findings=findings)


class RiskControlsCritic:
    def __init__(self, store: Store):
        self.store = store

    def review(self, run_id: str, candidate_id: str) -> CriticReport:
        findings = []
        for issue in self.store.list_issues(run_id):
            if issue["status"] != IssueStatus.CLOSED.value and issue["severity"] in {"BLOCKING", "MAJOR"}:
                findings.append(finding(IssueSeverity(issue["severity"]), "未决准确性的问题", issue["title"]))
        return CriticReport(run_id=run_id, candidate_id=candidate_id, critic="RISK_CONTROLS", verdict="REVISE" if findings else "ACCEPT", findings=findings)


class CriticLead:
    def __init__(self, store: Store):
        self.store = store
        self.data = DataEvidenceCritic()
        self.robustness = RobustnessCritic()
        self.execution = ExecutionCritic()
        self.controls = RiskControlsCritic(store)

    def review_all(self, run_id: str, candidate_id: str, *, comparisons=(), approved_aliases=frozenset(), operations=(), calculations=(), artifact_path: str | Path, expected_sha256: str, existing_comments: int = 0, existing_revisions: int = 0, expect_new_revisions: bool = True, final_requested: bool = False) -> list[CriticReport]:
        run = self.store.get_run(run_id)
        if run["current_candidate_id"] != candidate_id:
            raise DomainError("Cannot review a superseded candidate")
        return [
            self.data.review(run_id, candidate_id, comparisons, approved_aliases),
            self.robustness.review(run_id, candidate_id, operations, calculations),
            self.execution.review(
                run_id, candidate_id, artifact_path, expected_sha256, existing_comments,
                existing_revisions, expect_new_revisions, run["open_accuracy_issues"], final_requested,
            ),
            self.controls.review(run_id, candidate_id),
        ]
