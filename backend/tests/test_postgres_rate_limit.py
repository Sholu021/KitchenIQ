import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from limits import RateLimitItemPerMinute
from limits.strategies import FixedWindowRateLimiter

from app.core.postgres_rate_limit import PostgresRateLimitStorage


@pytest.fixture
def storage(monkeypatch):
    url = os.getenv("TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Temporary PostgreSQL not configured")
    monkeypatch.setenv("AUTH_RATE_LIMIT_DATABASE_URL", url)
    monkeypatch.setenv("AUTH_RATE_LIMIT_HMAC_KEY", "ci-only-rate-limit-secret-32-bytes")
    store = PostgresRateLimitStorage()
    with store.engine.begin() as conn:
        for statement in (Path(__file__).parents[1] / "sql" / "auth_rate_limit.sql").read_text().split(";"):
            if statement.strip():
                conn.execute(text(statement))
    yield store
    store.engine.dispose()


def test_atomic_concurrent_increments(storage):
    key = str(uuid4())
    with ThreadPoolExecutor(max_workers=4) as pool:
        counts = list(pool.map(lambda _: storage.incr(key, 60), range(20)))
    assert sorted(counts) == list(range(1, 21))
    assert storage.get(key) == 20


def test_fixed_window_and_hmac(storage):
    key = "synthetic-email-" + str(uuid4())
    limiter = FixedWindowRateLimiter(storage)
    item = RateLimitItemPerMinute(2)
    assert limiter.hit(item, key)
    assert limiter.hit(item, key)
    assert not limiter.hit(item, key)
    with storage.engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM auth_rate_limit_counters WHERE key_digest=:key"),
                            {"key": storage._digest(item.key_for(key))}).scalar_one() == 1


def test_expiration_and_cleanup(storage):
    key = str(uuid4())
    storage.incr(key, 60)
    with storage.engine.begin() as conn:
        conn.execute(text("UPDATE auth_rate_limit_counters SET expires_at=now()-interval '1 second' WHERE key_digest=:key"),
                     {"key": storage._digest(key)})
    assert storage.get(key) == 0
    assert storage.incr(key, 60) == 1


def test_database_failure_is_bounded(storage, monkeypatch):
    from sqlalchemy.exc import OperationalError
    def unavailable():
        raise OperationalError("synthetic", {}, Exception("private details"))
    monkeypatch.setattr(storage.engine, "begin", unavailable)
    with pytest.raises(HTTPException) as error:
        storage.incr("synthetic", 60)
    assert error.value.status_code == 503
    assert "private details" not in error.value.detail


def test_shared_capacity_preserves_existing_keys(storage, monkeypatch):
    with storage.engine.begin() as conn:
        baseline = conn.execute(text("SELECT count(*) FROM auth_rate_limit_counters WHERE expires_at > now()")).scalar_one()
    monkeypatch.setattr(storage, "max_keys", baseline + 1)
    def attempt(key):
        try:
            return storage.incr(key, 600)
        except HTTPException as exc:
            return exc.status_code
    keys = [str(uuid4()) for _ in range(4)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(attempt, keys))
    assert sorted(results) == [1, 503, 503, 503]
    assert storage.incr(keys[results.index(1)], 600) == 2
