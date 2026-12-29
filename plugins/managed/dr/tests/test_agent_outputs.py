import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from pydantic import ValidationError

from dr_controller.agent_outputs import load_agent_output, validate_agent_output, write_agent_output
from dr_controller.domain import DomainError

ROOT = Path(__file__).resolve().parents[1]


def output(role="accounting", **changes):
    data = {
        "schema_version": 1,
        "role": role,
        "run_id": "run-1",
        "candidate_id": "candidate-1",
        "verdict": "ACCEPT",
        "summary": "复核通过",
        "calculations": [
            {"metric": "售热收入", "old_value": "8,933.71", "new_value": "9,827.08", "formula": "8933.71 * 1.10", "unit": "万元", "evidence": "paragraph:1149"}
        ],
        "issues": [],
        "operations": [],
        "coverage": {},
        "artifacts": [],
    }
    data.update(changes)
    return data


def critic_output():
    return output(
        role="critic",
        verdict="ACCEPT",
        coverage={name: True for name in ("DATA_EVIDENCE", "ROBUSTNESS", "EXECUTION", "RISK_CONTROLS")},
    )


def generator_output():
    return output(
        role="generator",
        coverage={name: True for name in ("计划说明书", "标准条款", "监管协议", "托管协议", "尽调报告")},
        operations=[{
            "target": "paragraph:1:0:5", "evidence": "synthetic-source", "operation": "range_update",
            "old_value": "1.00", "new_value": "2.00", "review_required": False, "idempotency_key": "edit-1",
        }],
    )


def test_structured_accounting_output_round_trip(tmp_path):
    destination = write_agent_output(tmp_path / "accounting.json", output())
    loaded = load_agent_output(destination)
    assert loaded.role == "accounting"
    assert loaded.can_continue is True
    assert loaded.calculations[0].formula == "8933.71 * 1.10"
    assert loaded.calculations[0].unit == "万元"


def test_blocking_issue_requires_revise_and_stops_continuation():
    data = output(verdict="REVISE", issues=[{"severity": "BLOCKING", "title": "计算不一致", "evidence": "合计错误"}])
    result = validate_agent_output(data)
    assert result.can_continue is False
    with pytest.raises(DomainError, match="ACCEPT output contains"):
        validate_agent_output(output(verdict="ACCEPT", issues=data["issues"]))


def test_critic_requires_complete_coverage():
    incomplete = critic_output()
    incomplete["coverage"].pop("EXECUTION")
    with pytest.raises(DomainError, match="coverage is incomplete"):
        validate_agent_output(incomplete)


def test_word_execution_requires_verified_artifact():
    with pytest.raises(DomainError, match="requires at least one artifact"):
        validate_agent_output(output(role="word_execution"))
    valid = output(
        role="word_execution",
        artifacts=[{"path": "result.docx", "sha256": "a" * 64, "revision_count": 2, "state": "VERIFIED"}],
    )
    assert validate_agent_output(valid).artifacts[0].revision_count == 2


def test_schema_rejects_unknown_fields():
    with pytest.raises(ValidationError):
        validate_agent_output(output(unexpected="not allowed"))


def test_validate_agent_output_cli_returns_chinese_json(tmp_path):
    path = write_agent_output(tmp_path / "critic.json", critic_output())
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "source")
    process = subprocess.run(
        [sys.executable, str(ROOT / "controller" / "dr.py"), "validate-agent-output", str(path)],
        cwd=ROOT, env=env, text=True, capture_output=True, timeout=30,
    )
    assert process.returncode == 0, process.stderr
    result = json.loads(process.stdout)
    assert result["角色"] == "critic"
    assert result["结论"] == "ACCEPT"
    assert result["可继续"] is True
    assert result["覆盖率"]["EXECUTION"] is True


def test_source_output_is_structured_and_accepted():
    result = validate_agent_output(output(role="source"))
    assert result.role == "source"
    assert result.can_continue is True


def test_generator_requires_all_five_families_when_requested():
    result = validate_agent_output(generator_output(), require_families=True)
    assert result.can_continue is True
    incomplete = generator_output()
    incomplete["coverage"].pop("尽调报告")
    with pytest.raises(DomainError, match="Document family coverage is incomplete"):
        validate_agent_output(incomplete, require_families=True)
