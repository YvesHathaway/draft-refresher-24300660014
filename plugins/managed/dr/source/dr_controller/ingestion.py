from __future__ import annotations

from pathlib import Path
from typing import Iterable

from pydantic import BaseModel, Field

from .documents import sha256_file
from .domain import Comparison, DomainError, Fact, IssueSeverity, Unit, compare_facts
from .store import Store


class SourceManifest(BaseModel):
    deal_id: str
    document_type: str
    entity: str
    scope: str
    period: str
    unit: Unit
    audit_status: str = "未审计"
    local_reference: str
    source_key: str | None = None


class SourceIngestor:
    def __init__(self, store: Store):
        self.store = store

    def ingest_for_run(self, run_id: str, manifest: SourceManifest) -> dict:
        path = Path(manifest.local_reference)
        if not path.is_file():
            raise DomainError(f"Source file not found: {path}")
        if path.suffix.lower() not in {".docx", ".xlsx", ".pdf"}:
            raise DomainError(f"Unsupported source format: {path.suffix}")
        source = self.store.add_source_version(
            manifest.deal_id, manifest.document_type, manifest.entity, manifest.scope,
            manifest.period, str(manifest.unit), manifest.audit_status, str(path), sha256_file(path),
        )
        key = manifest.source_key or f"source:{source['source_version_id']}"
        self.store.add_branch(run_id, key, "source", {"source_version_id": source["source_version_id"], "document_type": manifest.document_type})
        return {**source, "branch_key": key}


class ConflictService:
    def __init__(self, store: Store):
        self.store = store

    def compare_and_record(self, run_id: str, left: Fact, right: Fact, dependents: list[str], approved_aliases: frozenset[tuple[str, str]] = frozenset()) -> Comparison:
        result = compare_facts(left, right, approved_aliases)
        if result == Comparison.CONFLICT:
            self.store.raise_issue(
                run_id,
                IssueSeverity.BLOCKING,
                "同口径数据冲突",
                f"{left.metric}: {left.amount.value}{left.amount.unit} / {right.amount.value}{right.amount.unit}",
                [f"{left.source_version_id}:{left.source_location}", f"{right.source_version_id}:{right.source_location}"],
                dependents,
            )
        elif result == Comparison.ALIAS_CANDIDATE:
            self.store.raise_issue(
                run_id,
                IssueSeverity.MINOR,
                "科目别名待确认",
                f"{left.metric} / {right.metric}",
                [left.source_location, right.source_location],
                [],
            )
        return result


class EvidenceBinder:
    def __init__(self, store: Store):
        self.store = store

    def bind(self, run_id: str, deal_id: str, fact: Fact) -> dict:
        fact_id = self.store.add_fact(deal_id, fact.metric, fact.entity, str(fact.scope), fact.period, str(fact.period_kind))
        version = self.store.add_fact_version(
            fact_id, str(fact.amount.value), str(fact.amount.unit), fact.source_version_id, fact.source_location,
        )
        branch_key = f"fact:{fact_id}"
        self.store.add_branch(run_id, branch_key, "fact", {"fact_id": fact_id, "metric": fact.metric})
        self.store.add_dependency(deal_id, fact.source_version_id, branch_key, "SOURCE")
        return {"fact_id": fact_id, "branch_key": branch_key, **version}
