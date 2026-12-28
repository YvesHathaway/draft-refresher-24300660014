import pytest

from dr_controller.domain import RunCreate
from dr_controller.orchestrator import Orchestrator
from dr_controller.store import Store


@pytest.fixture
def store(tmp_path):
    instance = Store(f"sqlite+pysqlite:///{tmp_path / 'dr-test.db'}")
    instance.register_package("0.1.0", "a" * 64)
    return instance


@pytest.fixture
def orchestrator(store):
    return Orchestrator(store)


@pytest.fixture
def run(orchestrator):
    return orchestrator.start(RunCreate(deal_id="synthetic-deal", package_version="0.1.0", max_attempts=3, max_rounds=3))
