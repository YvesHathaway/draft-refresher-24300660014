from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .domain import DomainError, EditOperation

SEVERITIES = {"BLOCKING", "MAJOR"}
CRITICS = {"DATA_EVIDENCE", "ROBUSTNESS", "EXECUTION", "RISK_CONTROLS"}
FAMILIES = {"计划说明书", "标准条款", "监管协议", "托管协议", "尽调报告"}


class Calculation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric: str
    old_value: str
    new_value: str
    formula: str
    unit: str
    evidence: str


class AgentIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    severity: Literal["BLOCKING", "MAJOR", "MINOR"]
    title: str
    evidence: str
    repair: str = ""


class AgentArtifact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    sha256: str
    revision_count: int = Field(ge=0)
    state: Literal["VERIFIED", "PENDING", "FAILED"]


class AgentOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int = Field(ge=1)
    role: Literal["source", "accounting", "generator", "critic", "word_execution"]
    run_id: str
    candidate_id: str
    verdict: Literal["ACCEPT", "REVISE", "NEEDS_REVIEW"]
    calculations: list[Calculation] = Field(default_factory=list)
    operations: list[dict[str, Any]] = Field(default_factory=list)
    issues: list[AgentIssue] = Field(default_factory=list)
    coverage: dict[str, bool] = Field(default_factory=dict)
    artifacts: list[AgentArtifact] = Field(default_factory=list)
    summary: str = ""

    @field_validator("operations")
    @classmethod
    def validate_operations(cls, operations):
        for operation in operations:
            EditOperation.model_validate(operation)
        return operations

    @property
    def can_continue(self) -> bool:
        return self.verdict == "ACCEPT" and not any(issue.severity in SEVERITIES for issue in self.issues)


def validate_agent_output(data: dict[str, Any], require_families: bool = False) -> AgentOutput:
    output = AgentOutput.model_validate(data)
    if require_families and output.role == "generator":
        missing = FAMILIES - set(output.coverage)
        if missing:
            raise DomainError("Document family coverage is incomplete: " + ", ".join(sorted(missing)))
        incomplete = sorted(family for family in FAMILIES if not output.coverage.get(family, False))
        if incomplete:
            raise DomainError("Document family coverage is not accepted: " + ", ".join(incomplete))
    if output.role == "critic":
        missing = CRITICS - set(output.coverage)
        if missing:
            raise DomainError("Critic coverage is incomplete: " + ", ".join(sorted(missing)))
        incomplete = sorted(name for name, accepted in output.coverage.items() if not accepted)
        if incomplete:
            raise DomainError("Critic coverage is not accepted: " + ", ".join(incomplete))
    if output.role == "word_execution":
        if not output.artifacts:
            raise DomainError("Word execution output requires at least one artifact")
        if any(artifact.state != "VERIFIED" for artifact in output.artifacts):
            raise DomainError("Word execution contains an unverified artifact")
    if output.verdict == "ACCEPT" and any(issue.severity in SEVERITIES for issue in output.issues):
        raise DomainError("ACCEPT output contains blocking or major issues")
    return output


def load_agent_output(path: str | Path, require_families: bool = False) -> AgentOutput:
    return validate_agent_output(json.loads(Path(path).read_text(encoding="utf-8")), require_families)


def write_agent_output(path: str | Path, data: dict[str, Any]) -> Path:
    output = validate_agent_output(data)
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_text(json.dumps(output.model_dump(mode="json"), ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(destination)
    return destination
