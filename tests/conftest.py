"""Isolated real-PostgreSQL fixtures. Connection URLs must come from environment."""
from __future__ import annotations

import os
import re
from collections.abc import Generator
from urllib.parse import urlsplit

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.models.base import Base
from app.models.duplicate import DuplicateDecision, SDItem  # noqa: F401


def _required_url(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"set {name} in the test environment")
    return value


if not os.getenv("APP_DATABASE_URL", "").strip():
    os.environ["APP_DATABASE_URL"] = _required_url("APP_DATABASE_TEST_URL")

from app import db as app_db


def _ensure_database(admin_url: str, test_url: str) -> None:
    database_name = urlsplit(test_url).path.lstrip("/")
    if not re.fullmatch(r"[A-Za-z0-9_]+", database_name):
        raise RuntimeError("APP_DATABASE_TEST_URL must name a simple isolated database")
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            exists = connection.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": database_name},
            ).scalar()
            if not exists:
                connection.exec_driver_sql(f'CREATE DATABASE "{database_name}"')
    finally:
        admin.dispose()


@pytest.fixture(scope="session")
def pg_engine() -> Generator[Engine, None, None]:
    test_url = _required_url("APP_DATABASE_TEST_URL")
    _ensure_database(_required_url("APP_DATABASE_ADMIN_URL"), test_url)
    engine = create_engine(test_url, pool_pre_ping=True, future=True)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield engine
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture()
def db_session(pg_engine: Engine) -> Generator[Session, None, None]:
    connection = pg_engine.connect()
    transaction = connection.begin()
    session = sessionmaker(
        bind=connection, autoflush=False, expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )()
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture()
def client(pg_engine: Engine) -> Generator[object, None, None]:
    from fastapi.testclient import TestClient

    connection = pg_engine.connect()
    transaction = connection.begin()
    session = sessionmaker(
        bind=connection, autoflush=False, expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )()

    def override_get_db():
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise

    from app.main import app

    app.dependency_overrides[app_db.get_db] = override_get_db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()
        session.close()
        transaction.rollback()
        connection.close()


HEADERS = {
    "X-Org-Id": "org-fable",
    "X-Site-Id": "site-north",
    "X-User-Id": "reviewer-fable",
    "X-User-Role": "reviewer",
}
MEMBER_HEADERS = {**HEADERS, "X-User-Id": "member-fable", "X-User-Role": "member"}
