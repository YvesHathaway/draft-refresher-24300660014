from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from .documents import DocxDocument, StatementMapping, map_statement_to_word
from .domain import DomainError, EditOperation, IssueSeverity
from .store import Store


class DefinitionChange(BaseModel):
    term: str
    old_text: str
    new_text: str
    evidence: str
    review_required: bool = False


class DocumentUpdateSpec(BaseModel):
    family: str
    document_path: str
    workbook_path: str | None = None
    definitions: list[DefinitionChange] = Field(default_factory=list)
    statements: list[StatementMapping] = Field(default_factory=list)


@dataclass
class GenerationResult:
    operations: list[EditOperation] = field(default_factory=list)
    submissions: list[dict[str, Any]] = field(default_factory=list)
    issues: list[dict[str, Any]] = field(default_factory=list)


class DocumentGenerator:
    def __init__(self, store: Store):
        self.store = store

    def generate(self, run_id: str, candidate_id: str, spec: DocumentUpdateSpec) -> GenerationResult:
        result = GenerationResult()
        document = DocxDocument(spec.document_path)
        for change in spec.definitions:
            key = hashlib.sha256(f"{run_id}:{candidate_id}:{spec.family}:{change.term}".encode()).hexdigest()
            result.operations.append(EditOperation(
                target=change.old_text,
                evidence=change.evidence,
                operation="replace",
                old_value=change.old_text,
                new_value=change.new_text,
                review_required=change.review_required,
                idempotency_key=key,
            ))
        if spec.statements:
            if not spec.workbook_path:
                raise DomainError(f"workbook_path is required for {spec.family} statement updates")
            for mapping in spec.statements:
                mapped = map_statement_to_word(spec.workbook_path, document, mapping, run_id, candidate_id)
                if mapped.mismatches:
                    issue = self.store.raise_issue(
                        run_id,
                        IssueSeverity.BLOCKING,
                        "上期数据映射不一致",
                        f"Table {mapping.word_table_index + 1}: {mapped.mismatches}",
                        [f"{spec.workbook_path}:{mapping.source_sheets}"],
                        [f"document:{spec.family}:table:{mapping.word_table_index + 1}"],
                        candidate_id,
                    )
                    result.issues.append(issue)
                elif mapped.operation is not None:
                    result.operations.append(mapped.operation)
        return result


class GeneratorLead:
    def __init__(self, store: Store):
        self.store = store
        self.generator = DocumentGenerator(store)

    def generate(self, run_id: str, candidate_id: str, specs: list[DocumentUpdateSpec]) -> GenerationResult:
        run = self.store.get_run(run_id)
        if run["current_candidate_id"] != candidate_id:
            raise DomainError("Generation requested for a superseded candidate")
        combined = GenerationResult()
        seen: set[str] = set()
        for spec in specs:
            if spec.family not in {"计划说明书", "标准条款", "监管协议", "托管协议", "尽调报告"}:
                raise DomainError(f"Unknown document family: {spec.family}")
            try:
                generated = self.generator.generate(run_id, candidate_id, spec)
                for operation in generated.operations:
                    if operation.idempotency_key in seen:
                        raise DomainError(f"Duplicate edit idempotency key: {operation.idempotency_key}")
                    seen.add(operation.idempotency_key)
                    self.store.add_edit_operation(run_id, candidate_id, operation)
                combined.operations.extend(generated.operations)
                combined.issues.extend(generated.issues)
                if generated.operations:
                    payload = {
                        "source_path": str(Path(spec.document_path).resolve()),
                        "operations": [operation.model_dump(mode="json") for operation in generated.operations],
                    }
                    operation_identity = ":".join(sorted(operation.idempotency_key for operation in generated.operations))
                    key = hashlib.sha256(f"{run_id}:{candidate_id}:{spec.family}:{operation_identity}".encode()).hexdigest()
                    submission = self.store.assign_submission(run_id, candidate_id, spec.family, payload, key)
                    combined.submissions.append(submission)
            except DomainError as exc:
                issue = self.store.raise_issue(
                    run_id, IssueSeverity.BLOCKING, f"{spec.family}生成失败", str(exc),
                    [spec.document_path], [f"document:{spec.family}"], candidate_id,
                )
                combined.issues.append(issue)
        return combined
