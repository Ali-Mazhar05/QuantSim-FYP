import os

import pytest
from hypothesis import settings as hypothesis_settings
from pydantic import SecretStr

from qs_risk.settings import RiskSettings

# 200 examples per property (C-NFR-04), derandomised so CI and local runs are the same.
# Imported under another name: "settings" is the service settings fixture below
hypothesis_settings.register_profile("qs", max_examples=200, derandomize=True, deadline=None)
hypothesis_settings.load_profile("qs")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Skip database tests when no database is available (CI always provides one)."""
    if os.environ.get("TEST_DATABASE_URL"):
        return
    skip = pytest.mark.skip(reason="TEST_DATABASE_URL is not set")
    for item in items:
        if "db" in item.keywords:
            item.add_marker(skip)


@pytest.fixture
def settings() -> RiskSettings:
    return RiskSettings(
        database_url=SecretStr("postgresql+asyncpg://unused:unused@127.0.0.1:1/unused"),
        redis_url=SecretStr("redis://127.0.0.1:1/0"),
        auth_jwks_url="http://127.0.0.1:1/jwks.json",
        content_hash="test-hash",
    )
