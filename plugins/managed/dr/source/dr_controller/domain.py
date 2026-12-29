from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator


class DomainError(ValueError):
    """Raised when a deterministic domain or workflow rule is violated."""


class StrEnum(str, Enum):
    def __str__(self) -> str:
        return self.value


class RunStatus(StrEnum):
    CREATED = "CREATED"
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    REBASING = "REBASING"
    RECOVERY_REQUIRED = "RECOVERY_REQUIRED"
    READY_FOR_APPROVAL = "READY_FOR_APPROVAL"
    COMPLETED = "COMPLETED"
    EXHAUSTED = "EXHAUSTED"
    CANCELLED = "CANCELLED"


class RunStage(StrEnum):
    INGEST = "INGEST"
    MODEL = "MODEL"
    GENERATE = "GENERATE"
    APPLY = "APPLY"
    GATE = "GATE"
    CRITIQUE = "CRITIQUE"
    REPAIR = "REPAIR"
    APPROVE = "APPROVE"
    EXPORT = "EXPORT"


class BranchState(StrEnum):
    PENDING = "PENDING"
    ELIGIBLE = "ELIGIBLE"
    RUNNING = "RUNNING"
    BLOCKED = "BLOCKED"
    STALE = "STALE"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


class IssueSeverity(StrEnum):
    BLOCKING = "BLOCKING"
    MAJOR = "MAJOR"
    MINOR = "MINOR"


class IssueStatus(StrEnum):
    OPEN = "OPEN"
    IN_REVIEW = "IN_REVIEW"
    RESOLVED_PENDING_RECHECK = "RESOLVED_PENDING_RECHECK"
    CLOSED = "CLOSED"


class ArtifactState(StrEnum):
    PENDING = "PENDING"
    VERIFIED = "VERIFIED"
    STALE = "STALE"
    QUARANTINED = "QUARANTINED"


class SubmissionStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    VERIFIED = "VERIFIED"
    FAILED = "FAILED"
    QUARANTINED = "QUARANTINED"


class Scope(StrEnum):
    CONSOLIDATED = "合并"
    PARENT = "母公司"
    ADJUSTED = "调整口径"


class PeriodKind(StrEnum):
    POINT_IN_TIME = "时点"
    YTD = "年初至期末"
    FULL_YEAR = "完整年度"
    ROLLING = "滚动期间"


class Unit(StrEnum):
    YUAN = "元"
    WAN_YUAN = "万元"
    YI_YUAN = "亿元"
    RATIO = "比率"
    PERCENT = "百分比"


class Comparison(StrEnum):
    MATCH = "MATCH"
    ALIAS_CANDIDATE = "ALIAS_CANDIDATE"
    SCOPE_DIFFERENCE = "SCOPE_DIFFERENCE"
    CONFLICT = "CONFLICT"


class ReconciliationBucket(StrEnum):
    VERIFIED = "VERIFIED"
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    MISSING = "MISSING"
    INCONSISTENT = "INCONSISTENT"


class ApprovalKind(StrEnum):
    COMPLETION = "COMPLETION"
    REBASE = "REBASE"


RUN_TRANSITIONS: dict[RunStatus, frozenset[RunStatus]] = {
    RunStatus.CREATED: frozenset({RunStatus.ACTIVE, RunStatus.CANCELLED}),
    RunStatus.ACTIVE: frozenset({
        RunStatus.READY_FOR_APPROVAL,
        RunStatus.PAUSED,
        RunStatus.REBASING,
        RunStatus.RECOVERY_REQUIRED,
        RunStatus.EXHAUSTED,
        RunStatus.CANCELLED,
    }),
    RunStatus.PAUSED: frozenset({
        RunStatus.ACTIVE,
        RunStatus.REBASING,
        RunStatus.RECOVERY_REQUIRED,
        RunStatus.CANCELLED,
    }),
    RunStatus.REBASING: frozenset({
        RunStatus.ACTIVE,
        RunStatus.PAUSED,
        RunStatus.RECOVERY_REQUIRED,
        RunStatus.EXHAUSTED,
        RunStatus.CANCELLED,
    }),
    RunStatus.RECOVERY_REQUIRED: frozenset({
        RunStatus.ACTIVE,
        RunStatus.REBASING,
        RunStatus.PAUSED,
        RunStatus.EXHAUSTED,
        RunStatus.CANCELLED,
    }),
    RunStatus.READY_FOR_APPROVAL: frozenset({
        RunStatus.COMPLETED,
        RunStatus.ACTIVE,
        RunStatus.REBASING,
        RunStatus.RECOVERY_REQUIRED,
        RunStatus.CANCELLED,
    }),
    RunStatus.COMPLETED: frozenset(),
    RunStatus.EXHAUSTED: frozenset(),
    RunStatus.CANCELLED: frozenset(),
}

STAGES = tuple(RunStage)
TERMINAL_STATES = frozenset({RunStatus.COMPLETED, RunStatus.EXHAUSTED, RunStatus.CANCELLED})
REQUIRED_CRITICS = ("DATA_EVIDENCE", "ROBUSTNESS", "EXECUTION", "RISK_CONTROLS")
ACCURACY_SEVERITIES = (IssueSeverity.BLOCKING, IssueSeverity.MAJOR)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return str(uuid4())


def ensure_transition(current: RunStatus, target: RunStatus) -> None:
    if current == target:
        return
    if target not in RUN_TRANSITIONS[current]:
        raise DomainError(f"Illegal run transition: {current.value} -> {target.value}")


def ensure_stage_transition(current: RunStage, target: RunStage) -> None:
    if current == target:
        return
    if target == RunStage.REPAIR:
        if current in {RunStage.INGEST, RunStage.MODEL, RunStage.GENERATE, RunStage.REPAIR}:
            raise DomainError(f"Illegal stage transition: {current.value} -> {target.value}")
        return
    if current == RunStage.REPAIR:
        return
    skips_optional_repair = current == RunStage.CRITIQUE and target == RunStage.APPROVE
    if not skips_optional_repair and STAGES.index(target) != STAGES.index(current) + 1:
        raise DomainError(f"Illegal stage transition: {current.value} -> {target.value}")


class Model(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, use_enum_values=True)


class Amount(Model):
    value: Decimal
    unit: Unit

    @field_validator("value", mode="before")
    @classmethod
    def parse_decimal(cls, value: Any) -> Decimal:
        try:
            result = Decimal(str(value).replace(",", ""))
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"Invalid decimal amount: {value!r}") from exc
        if not result.is_finite():
            raise ValueError("Amount must be finite")
        return result


_CURRENCY_MULTIPLIERS = {Unit.YUAN: Decimal(1), Unit.WAN_YUAN: Decimal(10_000), Unit.YI_YUAN: Decimal(100_000_000)}


def convert_amount(amount: Amount | Decimal | str | int, target: Unit, source: Unit | None = None) -> Amount:
    if not isinstance(amount, Amount):
        if source is None:
            raise DomainError("source unit is required when amount is not an Amount")
        amount = Amount(value=amount, unit=source)
    if amount.unit == target:
        return amount
    if amount.unit in _CURRENCY_MULTIPLIERS and target in _CURRENCY_MULTIPLIERS:
        yuan = amount.value * _CURRENCY_MULTIPLIERS[amount.unit]
        return Amount(value=yuan / _CURRENCY_MULTIPLIERS[target], unit=target)
    if {amount.unit, target} == {Unit.RATIO, Unit.PERCENT}:
        multiplier = Decimal(100) if amount.unit == Unit.RATIO else Decimal("0.01")
        return Amount(value=amount.value * multiplier, unit=target)
    raise DomainError(f"Cannot convert {amount.unit} to {target}")


class Fact(Model):
    metric: str
    entity: str
    scope: Scope
    period: str
    period_kind: PeriodKind
    amount: Amount
    source_version_id: str
    source_location: str
    aliases: tuple[str, ...] = ()

    def comparison_identity(self) -> tuple[str, str, str, str, str]:
        return (self.metric, self.entity, str(self.scope), self.period, str(self.period_kind))


def compare_facts(left: Fact, right: Fact, approved_aliases: frozenset[tuple[str, str]] = frozenset()) -> Comparison:
    if left.comparison_identity() != right.comparison_identity():
        alias_pair = (left.metric, right.metric)
        reverse_pair = (right.metric, left.metric)
        same_except_metric = (
            left.entity == right.entity
            and left.scope == right.scope
            and left.period == right.period
            and left.period_kind == right.period_kind
        )
        if same_except_metric and (alias_pair in approved_aliases or reverse_pair in approved_aliases):
            pass
        elif same_except_metric and left.metric != right.metric:
            return Comparison.ALIAS_CANDIDATE
        else:
            return Comparison.SCOPE_DIFFERENCE
    normalized_left = convert_amount(left.amount, Unit.YUAN) if left.amount.unit in _CURRENCY_MULTIPLIERS else convert_amount(left.amount, Unit.RATIO)
    normalized_right = convert_amount(right.amount, Unit.YUAN) if right.amount.unit in _CURRENCY_MULTIPLIERS else convert_amount(right.amount, Unit.RATIO)
    return Comparison.MATCH if normalized_left.value == normalized_right.value else Comparison.CONFLICT


class EditOperation(Model):
    target: str
    evidence: str
    operation: Literal["insert", "delete", "replace", "table_insert_column", "table_update_cell", "paragraph_update", "range_update"]
    old_value: Any = None
    new_value: Any = None
    review_required: bool = False
    idempotency_key: str = Field(default_factory=new_id)


class SpecialistProposal(Model):
    run_id: str
    candidate_id: str
    role: str
    operations: list[EditOperation]


class CriticReport(Model):
    run_id: str
    candidate_id: str
    critic: Literal["DATA_EVIDENCE", "ROBUSTNESS", "EXECUTION", "RISK_CONTROLS"]
    verdict: Literal["ACCEPT", "REVISE"]
    findings: list[dict[str, Any]] = Field(default_factory=list)


class Approval(Model):
    actor: str
    kind: ApprovalKind
    decision: Literal["APPROVED", "REJECTED"]
    evidence: str = ""


class IssueResolution(Model):
    actor: str
    decision: str
    evidence: str


class RunCreate(Model):
    deal_id: str
    package_version: str
    max_attempts: int = Field(default=3, ge=1, le=20)
    max_rounds: int = Field(default=3, ge=1, le=20)


class WorkerRegistration(Model):
    worker_id: str
    device_name: str
    package_version: str
    lease_seconds: int = Field(default=60, ge=5, le=3600)


class WorkerResult(Model):
    worker_id: str
    fencing_token: int
    idempotency_key: str
    success: bool
    result: dict[str, Any] = Field(default_factory=dict)
