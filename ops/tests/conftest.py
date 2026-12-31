from __future__ import annotations

import os
from typing import Iterator

import pytest

from app import config
from app.db import close_pools, db_session, init_db, set_effective_dry_run

_ALL_TABLES = (
    "replacement_events",
    "jobs",
    "client_delivered_history",
    "leads",
    "batch_companies",
    "batches",
    "clients",
    "company_signals_cache",
    "domains_cache",
    "email_cache",
    "app_settings",
)


def _resolve_test_db_url() -> str:
    return (
        os.environ.get("TEST_DATABASE_URL")
        or config.settings.test_database_url
        or "postgresql://datazo:datazo_change_me@localhost:5432/datazo_ops_test"
    )


@pytest.fixture(scope="session", autouse=True)
def _configure_test_database() -> Iterator[None]:
    url = _resolve_test_db_url()
    config.settings.database_url = url
    config.settings.dry_run = True
    try:
        init_db(url)
    except Exception as exc:
        pytest.skip(f"PostgreSQL test database unavailable ({url}): {exc}")
    yield
    close_pools()


@pytest.fixture(autouse=True)
def _clean_db() -> Iterator[None]:
    with db_session() as conn:
        conn.execute(
            f"TRUNCATE TABLE {', '.join(_ALL_TABLES)} RESTART IDENTITY CASCADE"
        )
    set_effective_dry_run(True)
    yield
