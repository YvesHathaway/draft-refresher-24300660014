from decimal import Decimal

import pytest

from dr_controller.domain import (
    Amount,
    Comparison,
    DomainError,
    Fact,
    PeriodKind,
    Scope,
    Unit,
    compare_facts,
    convert_amount,
)


def test_currency_and_ratio_conversion():
    assert convert_amount(Amount(value="1.25", unit=Unit.WAN_YUAN), Unit.YUAN).value == Decimal("12500")
    assert convert_amount(Amount(value="1", unit=Unit.YI_YUAN), Unit.WAN_YUAN).value == Decimal("10000")
    assert convert_amount(Amount(value="0.2628", unit=Unit.RATIO), Unit.PERCENT).value == Decimal("26.28")
    assert convert_amount(Amount(value="26.28", unit=Unit.PERCENT), Unit.RATIO).value == Decimal("0.2628")


def test_invalid_unit_conversion_is_rejected():
    with pytest.raises(DomainError):
        convert_amount(Amount(value="1", unit=Unit.WAN_YUAN), Unit.PERCENT)


def fact(metric="营业收入", value="3509.44", unit=Unit.WAN_YUAN, scope=Scope.CONSOLIDATED):
    return Fact(
        metric=metric,
        entity="synthetic-issuer",
        scope=scope,
        period="2026Q1",
        period_kind=PeriodKind.YTD,
        amount=Amount(value=value, unit=unit),
        source_version_id="source-1",
        source_location="sheet!A1",
    )


def test_fact_comparison_requires_scope_and_metric_reconciliation():
    same_value_in_yuan = fact(value="35094400", unit=Unit.YUAN)
    assert compare_facts(fact(), same_value_in_yuan) == Comparison.MATCH
    assert compare_facts(fact(), fact(value="4159.44")) == Comparison.CONFLICT
    assert compare_facts(fact(), fact(scope=Scope.PARENT)) == Comparison.SCOPE_DIFFERENCE
    assert compare_facts(fact(), fact(metric="光伏运营")) == Comparison.ALIAS_CANDIDATE


def test_approved_alias_can_match_after_unit_normalization():
    left = fact(metric="光伏运营", value="557.20")
    right = fact(metric="管理服务", value="557.20")
    aliases = frozenset({("光伏运营", "管理服务")})
    assert compare_facts(left, right, aliases) == Comparison.MATCH
