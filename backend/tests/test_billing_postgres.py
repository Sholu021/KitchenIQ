"""Concurrency regression using the disposable CI PostgreSQL service."""
import asyncio
import os
import threading
import time

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.v1 import billing
from app.core.database import Base, get_db
from app.core.security import get_password_hash
from app.main import app
from app.models.billing import BillingSubscription
from app.models.models import Organization, User


POSTGRES_URL = os.getenv("TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not POSTGRES_URL, reason="Requires disposable CI PostgreSQL")


def test_concurrent_checkout_serializes_on_organization(monkeypatch):
    for name, value in {
        "BILLING_MODE": "test", "BILLING_ENVIRONMENT": "ci",
        "RAZORPAY_KEY_ID": "rzp_test_key", "RAZORPAY_KEY_SECRET": "test-api-secret",
        "RAZORPAY_WEBHOOK_SECRET": "test-webhook-secret",
        "RAZORPAY_PLAN_ID_MONTHLY": "plan_monthly", "RAZORPAY_PLAN_ID_ANNUAL": "plan_annual",
    }.items():
        monkeypatch.setenv(name, value)
    engine = create_engine(POSTGRES_URL, pool_pre_ping=True)
    factory = sessionmaker(bind=engine, autoflush=False)
    Base.metadata.create_all(bind=engine)
    old_overrides = app.dependency_overrides.copy()
    calls = []
    lock = threading.Lock()

    def mock(method, path, *args, **kwargs):
        if path == "/plans/plan_monthly":
            return {"id": "plan_monthly", "period": "monthly", "interval": 1, "item": {"amount": 299900, "currency": "INR"}}
        if method == "POST" and path == "/subscriptions":
            with lock:
                calls.append(path)
            time.sleep(0.1)
            return {"id": "sub_concurrent", "plan_id": "plan_monthly", "status": "created"}
        if method == "GET" and path == "/subscriptions/sub_concurrent":
            return {"id": "sub_concurrent", "plan_id": "plan_monthly", "status": "created", "quantity": 1,
                    "notes": {"organization_id": str(org_id), "billing_cycle": "monthly"}}
        pytest.fail("Unexpected provider request")

    monkeypatch.setattr(billing, "_razorpay_request", mock)
    try:
        with factory() as db:
            org = Organization(name="Billing concurrent test")
            db.add(org)
            db.flush()
            org_id = org.id
            db.add(User(organization_id=org_id, full_name="Test owner", email="billing-concurrency@example.com",
                        hashed_password=get_password_hash("testpass"), role="Owner", is_active=True))
            db.commit()

        def override():
            with factory() as db:
                yield db
        app.dependency_overrides[get_db] = override

        async def exercise():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                login = await client.post("/api/v1/auth/login", json={"email": "billing-concurrency@example.com", "password": "testpass"})
                assert login.status_code == 200
                headers = {"X-CSRF-Token": login.cookies["kitcheniq_csrf"]}
                results = await asyncio.gather(*[
                    client.post("/api/v1/billing/subscriptions", json={"billing_cycle": "monthly", "billing_mode": "test"}, headers=headers)
                    for _ in range(2)
                ])
                assert [r.status_code for r in results] == [200, 200], [r.text for r in results]
                assert all(r.json()["subscription_id"] == "sub_concurrent" for r in results)
        asyncio.run(exercise())
        assert len(calls) == 1
        with factory() as db:
            assert db.query(BillingSubscription).filter_by(organization_id=org_id).count() == 1
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(old_overrides)
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_legacy_pro_stops_migration_before_schema_changes(monkeypatch):
    import runpy
    from pathlib import Path
    from sqlalchemy.exc import DBAPIError

    migration = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                                    "alembic/versions/billing_entitlement_20261225.py"))
    engine = create_engine(POSTGRES_URL)
    try:
        with engine.connect() as conn:
            conn.exec_driver_sql("CREATE TEMP TABLE organizations (subscription_tier text, subscription_status text)")
            conn.exec_driver_sql("INSERT INTO organizations VALUES ('Pro', 'active')")
            monkeypatch.setattr(migration["op"], "execute", conn.exec_driver_sql)
            with pytest.raises(DBAPIError, match="Reconcile legacy Pro"):
                migration["upgrade"]()
            conn.rollback()
            with pytest.raises(RuntimeError, match="Preserve the payment ledger"):
                migration["downgrade"]()
    finally:
        engine.dispose()
