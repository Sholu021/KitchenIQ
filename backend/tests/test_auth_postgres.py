"""PostgreSQL integration coverage for concurrent refresh-token rotation.

This test is intentionally separate from the SQLite unit suite: SQLite does not
implement SELECT ... FOR UPDATE and therefore cannot verify row-lock behavior.
"""
import asyncio
import os

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app.core.database import Base, get_db
from app.core.security import get_password_hash
from app.main import app
from app.models.models import Organization, User, AuthSessionRecord

POSTGRES_URL = os.getenv("TEST_POSTGRES_URL")


def _assert_disposable_test_database(test_url: str) -> None:
    """Refuse destructive schema cleanup unless this is clearly a test database."""
    test_db = make_url(test_url)
    database_name = (test_db.database or "").lower()
    if not database_name.endswith(("_test", "_testing")):
        raise RuntimeError(
            "Refusing PostgreSQL integration tests: TEST_POSTGRES_URL must target "
            "a dedicated database whose name ends in '_test' or '_testing'."
        )

    production_url = os.getenv("DATABASE_URL")
    if production_url:
        production_db = make_url(production_url)
        same_database = (
            test_db.drivername == production_db.drivername
            and test_db.host == production_db.host
            and test_db.port == production_db.port
            and test_db.database == production_db.database
        )
        if same_database:
            raise RuntimeError(
                "Refusing PostgreSQL integration tests: TEST_POSTGRES_URL points "
                "to the configured DATABASE_URL database."
            )
pytestmark = pytest.mark.skipif(
    not POSTGRES_URL,
    reason="TEST_POSTGRES_URL is required for PostgreSQL concurrency coverage",
)


@pytest.fixture(scope="module")
def postgres_app():
    _assert_disposable_test_database(POSTGRES_URL)
    engine = create_engine(POSTGRES_URL, pool_pre_ping=True)
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    # CI supplies a dedicated, disposable PostgreSQL database for this job.
    Base.metadata.create_all(bind=engine)
    original_overrides = app.dependency_overrides.copy()

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db

    db = TestingSession()
    try:
        org = Organization(name="Postgres Refresh Concurrency")
        db.add(org)
        db.flush()
        user = User(
            organization_id=org.id,
            full_name="Refresh Test Owner",
            email="refresh-postgres@example.com",
            hashed_password=get_password_hash("testpass"),
            role="Owner",
            is_active=True,
        )
        db.add(user)
        db.commit()
    finally:
        db.close()

    yield

    app.dependency_overrides.clear()
    app.dependency_overrides.update(original_overrides)
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def test_concurrent_refresh_requests_serialize_on_postgres_row_lock(postgres_app):
    async def exercise():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
        ) as client:
            login = await client.post(
                "/api/v1/auth/login",
                json={
                    "email": "refresh-postgres@example.com",
                    "password": "testpass",
                },
            )
            assert login.status_code == 200
            original_refresh = login.cookies["kitcheniq_refresh"]

            # Both requests deliberately present the same original token at
            # nearly the same time, using independent request DB sessions.
            responses = await asyncio.gather(
                client.post(
                    "/api/v1/auth/refresh",
                    json={"refresh_token": original_refresh},
                ),
                client.post(
                    "/api/v1/auth/refresh",
                    json={"refresh_token": original_refresh},
                ),
            )

            statuses = sorted(response.status_code for response in responses)
            assert statuses == [200, 409], [
                (response.status_code, response.text) for response in responses
            ]

            winner = next(response for response in responses if response.status_code == 200)
            current_access = winner.cookies["kitcheniq_access"]
            me = await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {current_access}"},
            )
            assert me.status_code == 200

            db = TestingSessionLocal()
            try:
                session = db.query(AuthSessionRecord).one()
                assert session.revoked_at is None
                assert session.previous_refresh_token_jti is not None
                assert session.refresh_rotated_at is not None
            finally:
                db.close()

    # Keep the independent session factory available to the async assertions.
    engine = create_engine(POSTGRES_URL, pool_pre_ping=True)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    try:
        asyncio.run(exercise())
    finally:
        engine.dispose()
