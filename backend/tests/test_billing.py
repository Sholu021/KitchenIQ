import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone

import pytest

from app.api.v1 import billing
from app.models.billing import BillingPayment, BillingSubscription, BillingWebhookEvent
from app.models.models import Organization

real_razorpay_request = billing._razorpay_request


@pytest.fixture(autouse=True)
def test_billing_configuration(monkeypatch):
    for name, value in {
        "BILLING_MODE": "test", "BILLING_ENVIRONMENT": "ci",
        "RAZORPAY_KEY_ID": "rzp_test_key", "RAZORPAY_KEY_SECRET": "api-secret",
        "RAZORPAY_WEBHOOK_SECRET": "test-secret",
        "RAZORPAY_PLAN_ID_MONTHLY": "plan_monthly", "RAZORPAY_PLAN_ID_ANNUAL": "plan_annual",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(billing, "_razorpay_request", lambda *a, **k: pytest.fail("unmocked provider request"))


def login(client, email="owner_a@test.com"):
    res = client.post("/api/v1/auth/login", json={"email": email, "password": "testpass"})
    assert res.status_code == 200
    return {"X-CSRF-Token": res.cookies["kitcheniq_csrf"]}


@pytest.fixture
def managed(db, seed_test_data):
    record = BillingSubscription(
        organization_id=seed_test_data["org_a_id"], user_id=seed_test_data["owner_a"].id,
        billing_cycle="monthly", razorpay_subscription_id="sub_test", status="created",
        billing_mode="test", provider_plan_id="plan_monthly", amount_paise=299900, currency="INR",
    )
    db.add(record)
    db.commit()
    return record


@pytest.fixture
def provider(monkeypatch, managed):
    start = int((datetime.now(timezone.utc) - timedelta(days=1)).timestamp())
    end = int((datetime.now(timezone.utc) + timedelta(days=29)).timestamp())
    sub = {"id": managed.razorpay_subscription_id, "plan_id": "plan_monthly",
           "status": "active", "quantity": 1, "paid_count": 1,
           "notes": {"organization_id": str(managed.organization_id), "billing_cycle": "monthly"},
           "current_start": start, "current_end": end}
    payment = {"id": "pay_test", "status": "captured", "captured": True, "amount": 299900,
               "amount_refunded": 0, "currency": "INR", "invoice_id": "inv_test"}
    invoice = {"id": "inv_test", "subscription_id": "sub_test", "payment_id": "pay_test",
               "status": "paid", "amount": 299900, "amount_paid": 299900, "amount_due": 0,
               "currency": "INR", "billing_start": start, "billing_end": end}
    calls = []

    def request(method, path, key, secret, **kwargs):
        assert key == "rzp_test_key" and secret == "api-secret"
        calls.append((method, path))
        if method == "POST" and path == "/subscriptions/sub_test/cancel":
            assert kwargs["json"] == {"cancel_at_cycle_end": 1}
            return {"id": "sub_test", "status": "active"}
        assert method == "GET"
        return {"/subscriptions/sub_test": sub, f"/payments/{payment['id']}": payment, f"/invoices/{invoice['id']}": invoice}[path]

    monkeypatch.setattr(billing, "_razorpay_request", request)
    return {"sub": sub, "payment": payment, "invoice": invoice, "calls": calls}


def verify(client, headers, signature=None, sub="sub_test", payment_id="pay_test"):
    signature = signature or hmac.new(b"api-secret", f"{payment_id}|{sub}".encode(), hashlib.sha256).hexdigest()
    return client.post("/api/v1/billing/subscriptions/verify", json={
        "razorpay_payment_id": payment_id, "razorpay_subscription_id": sub, "razorpay_signature": signature,
    }, headers=headers)


def webhook(client, name, *, sub="sub_test", payment=False, at=None, event_id="evt_test", body=None):
    if body is None:
        payload = {"subscription": {"entity": {"id": sub}}}
        if payment:
            payload["payment"] = {"entity": {"id": "pay_test"}}
        body = json.dumps({"event": name, "created_at": at or int(datetime.now(timezone.utc).timestamp()), "payload": payload},
                          separators=(",", ":")).encode()
    return client.post("/api/v1/billing/webhook", content=body, headers={
        "X-Razorpay-Signature": hmac.new(b"test-secret", body, hashlib.sha256).hexdigest(),
        "X-Razorpay-Event-Id": event_id,
    })


def org_for(db, record):
    db.expire_all()
    return db.query(Organization).filter_by(id=record.organization_id).one()


def test_captured_paid_invoice_activates_and_replay_never_extends(client, db, managed, provider):
    headers = login(client)
    assert verify(client, headers).json() == {"status": "active", "tier": "Pro"}
    org = org_for(db, managed)
    assert org.subscription_tier == "Pro"
    end = org.subscription_expires_at
    assert end is not None
    assert db.query(BillingPayment).count() == 1
    assert verify(client, headers).status_code == 200
    assert org_for(db, managed).subscription_expires_at == end
    assert db.query(BillingPayment).count() == 1


@pytest.mark.parametrize("entity,key,value", [
    ("payment", "status", "authorized"), ("payment", "captured", False),
    ("payment", "amount", 100), ("payment", "currency", "USD"),
    ("payment", "amount_refunded", 1), ("payment", "invoice_id", None),
    ("invoice", "status", "issued"), ("invoice", "subscription_id", "sub_other"),
    ("invoice", "payment_id", "pay_other"), ("invoice", "amount_paid", 100),
    ("invoice", "amount_due", 1), ("invoice", "billing_end", None),
    ("invoice", "billing_start", 1), ("sub", "paid_count", 0),
    ("sub", "status", "authenticated"),
])
def test_unverified_payments_never_grant_pro(client, db, managed, provider, entity, key, value):
    provider[entity][key] = value
    res = verify(client, login(client))
    assert res.status_code == 202, res.text
    assert res.json()["status"] == "pending"
    assert org_for(db, managed).subscription_tier == "Free"
    assert db.query(BillingPayment).count() == 0


@pytest.mark.parametrize("field,value", [("plan_id", "plan_other"), ("notes", {"organization_id": "99"}), ("quantity", 2)])
def test_provider_subscription_mismatch_rejected(client, db, managed, provider, field, value):
    provider["sub"][field] = value
    assert verify(client, login(client)).status_code == 409
    assert org_for(db, managed).subscription_tier == "Free"


def test_signature_and_tenant_ownership(client, db, managed, provider):
    assert verify(client, login(client), "0" * 64).status_code == 400
    assert verify(client, login(client, "owner_b@test.com")).status_code == 404
    assert provider["calls"] == []
    assert db.query(BillingPayment).count() == 0


def test_wrong_mode_cannot_reuse_or_verify(client, db, managed, provider, monkeypatch):
    managed.billing_mode = "live"
    db.commit()
    assert verify(client, login(client)).status_code == 404
    assert webhook(client, "subscription.activated").json() == {"status": "ignored"}
    assert provider["calls"] == []


def test_activation_without_charge_is_not_entitlement(client, db, managed, provider):
    assert webhook(client, "subscription.activated").json() == {"status": "ok"}
    assert org_for(db, managed).subscription_tier == "Free"
    assert db.query(BillingPayment).count() == 0


def test_charged_webhook_verifies_and_deduplicates_signed_body(client, db, managed, provider):
    now = int(datetime.now(timezone.utc).timestamp())
    assert webhook(client, "subscription.charged", payment=True, at=now).status_code == 200
    assert org_for(db, managed).subscription_tier == "Pro"
    assert webhook(client, "subscription.charged", payment=True, at=now, event_id="different_header").json() == {"status": "ok", "duplicate": True}
    assert db.query(BillingPayment).count() == 1
    assert db.query(BillingWebhookEvent).count() == 1


def test_charged_webhook_retry_after_provider_evidence_arrives(client, db, managed, provider):
    now = int(datetime.now(timezone.utc).timestamp())
    provider["payment"]["captured"] = False
    assert webhook(client, "subscription.charged", payment=True, at=now).status_code == 503
    assert org_for(db, managed).subscription_tier == "Free"
    provider["payment"]["captured"] = True
    assert webhook(client, "subscription.charged", payment=True, at=now).status_code == 200
    assert org_for(db, managed).subscription_tier == "Pro"


def test_stale_webhook_cannot_revoke_prepaid_access(client, db, managed, provider):
    now = int(datetime.now(timezone.utc).timestamp())
    assert webhook(client, "subscription.charged", payment=True, at=now).status_code == 200
    assert webhook(client, "subscription.cancelled", at=now - 1, event_id="evt_older").json()["stale"]
    assert org_for(db, managed).subscription_tier == "Pro"
    assert managed.status == "active"
    provider["sub"]["status"] = "halted"
    assert webhook(client, "subscription.halted", at=now + 1, event_id="evt_halted").status_code == 200
    assert org_for(db, managed).subscription_tier == "Pro"
    assert managed.status == "halted"


def test_old_subscription_cannot_change_current(client, db, managed, provider):
    db.add(BillingSubscription(
        organization_id=managed.organization_id, user_id=managed.user_id, billing_cycle="monthly",
        razorpay_subscription_id="sub_newer", status="created", billing_mode="test",
        provider_plan_id="plan_monthly", amount_paise=299900, currency="INR",
    ))
    db.commit()
    assert webhook(client, "subscription.charged", payment=True).json()["stale"]
    assert provider["calls"] == []
    assert org_for(db, managed).subscription_tier == "Free"


def test_expired_paid_entitlement_downgrades_on_authenticated_request(client, db, managed, provider):
    headers = login(client)
    assert verify(client, headers).status_code == 200
    managed.paid_through = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    res = client.get("/api/v1/auth/organization")
    assert res.status_code == 200
    assert res.json()["subscription_tier"] == "Free"


def test_cancellation_preserves_paid_through_and_is_idempotent(client, db, managed, provider):
    headers = login(client)
    assert verify(client, headers).status_code == 200
    end = org_for(db, managed).subscription_expires_at
    for _ in range(2):
        assert client.post("/api/v1/billing/subscriptions/cancel", json={"billing_mode": "test"}, headers=headers).json()["status"] == "cancelled_pending"
    assert provider["calls"].count(("POST", "/subscriptions/sub_test/cancel")) == 1
    assert org_for(db, managed).subscription_expires_at == end


def test_create_subscription_validates_price_and_rejects_conflicting_checkout(client, db, seed_test_data, monkeypatch):
    calls = []
    def mock(method, path, *args, **kwargs):
        calls.append((method, path))
        if path == "/plans/plan_monthly":
            return {"id": "plan_monthly", "period": "monthly", "interval": 1, "item": {"amount": 299900, "currency": "INR"}}
        assert method == "POST" and path == "/subscriptions"
        return {"id": "sub_created_once", "status": "created", "plan_id": "plan_monthly"}
    monkeypatch.setattr(billing, "_razorpay_request", mock)
    headers = login(client)
    first = client.post("/api/v1/billing/subscriptions", json={"billing_cycle": "monthly", "billing_mode": "test"}, headers=headers)
    assert first.status_code == 200, first.text
    assert first.json()["amount_paise"] == 299900
    second = client.post("/api/v1/billing/subscriptions", json={"billing_cycle": "annual", "billing_mode": "test"}, headers=headers)
    assert second.status_code == 409
    assert len(calls) == 2
    assert db.query(BillingSubscription).count() == 1


def test_bad_plan_never_creates_subscription(client, seed_test_data, monkeypatch):
    def mock(method, path, *args, **kwargs):
        assert method == "GET"
        return {"id": "plan_monthly", "period": "monthly", "interval": 1, "item": {"amount": 1, "currency": "INR"}}
    monkeypatch.setattr(billing, "_razorpay_request", mock)
    assert client.post("/api/v1/billing/subscriptions", json={"billing_cycle": "monthly", "billing_mode": "test"}, headers=login(client)).status_code == 503


def test_invalid_signature_json_timestamp_size_and_unknown_subscription(client):
    assert client.post("/api/v1/billing/webhook", content="{}", headers={"X-Razorpay-Signature": "invalid"}).status_code == 400
    assert webhook(client, "", body=b"not-json").status_code == 400
    assert webhook(client, "", body=b"{}").status_code == 400
    assert client.post("/api/v1/billing/webhook", content=b"{}", headers={"Content-Length": str(64 * 1024 + 1)}).status_code == 413
    assert webhook(client, "subscription.activated", sub="sub_unknown").json() == {"status": "ignored"}


@pytest.mark.parametrize("name,value", [
    ("BILLING_MODE", "disabled"), ("BILLING_MODE", "unknown"),
    ("BILLING_ENVIRONMENT", "production"), ("RAZORPAY_KEY_ID", "rzp_live_key"),
    ("RAZORPAY_KEY_SECRET", ""), ("RAZORPAY_WEBHOOK_SECRET", ""),
    ("RAZORPAY_PLAN_ID_MONTHLY", "invalid"), ("RAZORPAY_PLAN_ID_ANNUAL", "plan_monthly"),
])
def test_invalid_config_disables_checkout_and_webhook(client, seed_test_data, monkeypatch, name, value):
    from app.api.v1 import billing
    monkeypatch.setenv(name, value)
    monkeypatch.setattr(billing, "_razorpay_request", lambda *a, **k: pytest.fail("provider called"))
    login = client.post("/api/v1/auth/login", json={"email": "owner_a@test.com", "password": "testpass"})
    headers = {"X-CSRF-Token": login.cookies["kitcheniq_csrf"]}
    assert client.post("/api/v1/billing/subscriptions", json={"billing_cycle": "monthly", "billing_mode": "test"}, headers=headers).status_code == 503
    assert client.post("/api/v1/billing/webhook", content="{}").status_code == 503


def test_default_disabled(monkeypatch):
    from app.core.billing_config import billing_config
    from fastapi import HTTPException
    monkeypatch.delenv("BILLING_MODE", raising=False)
    with pytest.raises(HTTPException) as err:
        billing_config()
    assert err.value.status_code == 503


def test_provider_errors_do_not_expose_sensitive_details(monkeypatch):
    import httpx
    from app.api.v1 import billing
    from fastapi import HTTPException
    request = httpx.Request("GET", "https://api.razorpay.com/v1/payments")
    monkeypatch.setattr(httpx, "request", lambda *a, **k: httpx.Response(400, request=request, json={"error": {"description": "secret-provider-detail"}}))
    with pytest.raises(HTTPException) as err:
        real_razorpay_request("GET", "/payments", "key", "secret")
    assert err.value.status_code == 502
    assert "secret" not in err.value.detail


def test_checkout_environment_mismatch_never_calls_provider(client, seed_test_data):
    result = client.post("/api/v1/billing/subscriptions", json={"billing_cycle": "monthly", "billing_mode": "live"}, headers=login(client))
    assert result.status_code == 409


def test_legacy_managed_subscription_cannot_be_reused(client, db, managed):
    managed.billing_mode = None
    db.commit()
    result = client.post("/api/v1/billing/subscriptions", json={"billing_cycle": "monthly", "billing_mode": "test"}, headers=login(client))
    assert result.status_code == 409


def test_wrong_environment_paid_entitlement_not_accepted(client, db, managed, provider, monkeypatch):
    assert verify(client, login(client)).status_code == 200
    monkeypatch.setenv("BILLING_ENVIRONMENT", "production")
    assert client.get("/api/v1/auth/organization").json()["subscription_tier"] == "Free"


def test_new_verified_invoice_extends_entitlement_once(client, db, managed, provider):
    headers = login(client)
    assert verify(client, headers).status_code == 200
    old_end = managed.paid_through
    start = int((datetime.now(timezone.utc) - timedelta(hours=1)).timestamp())
    end = int((datetime.now(timezone.utc) + timedelta(days=30)).timestamp())
    provider["sub"].update(current_start=start, current_end=end, paid_count=2)
    provider["payment"].update(id="pay_renewal", invoice_id="inv_renewal")
    provider["invoice"].update(id="inv_renewal", payment_id="pay_renewal", billing_start=start, billing_end=end)
    assert verify(client, headers, payment_id="pay_renewal").status_code == 200
    assert managed.paid_through > old_end
    assert db.query(BillingPayment).count() == 2
    assert verify(client, headers, payment_id="pay_renewal").status_code == 200
    assert db.query(BillingPayment).count() == 2


def test_delayed_charge_preserves_watermark(client, db, managed, provider):
    now = int(datetime.now(timezone.utc).timestamp())
    assert webhook(client, "subscription.activated", at=now).status_code == 200
    watermark = managed.last_webhook_event_at
    result = webhook(client, "subscription.charged", payment=True, at=now - 10, event_id="evt_late")
    assert result.json()["delayed"]
    assert org_for(db, managed).subscription_tier == "Pro"
    assert managed.last_webhook_event_at == watermark
    assert db.query(BillingPayment).count() == 1


def refund_event(client, event_id="evt_refund"):
    body = json.dumps({"event": "refund.processed", "created_at": int(datetime.now(timezone.utc).timestamp()),
                       "payload": {"refund": {"entity": {"id": "rfnd_" + event_id, "payment_id": "pay_test"}}}}).encode()
    return webhook(client, "refund.processed", body=body, event_id=event_id)


def test_refund_retry_partial_full_and_replay(client, db, managed, provider):
    headers = login(client)
    assert verify(client, headers).status_code == 200
    assert refund_event(client).status_code == 503
    assert db.query(BillingWebhookEvent).filter_by(event_id="test:evt_refund").count() == 0
    provider["payment"].update(amount_refunded=100, refund_status="partial")
    assert refund_event(client).json()["status"] == "review"
    assert org_for(db, managed).subscription_tier == "Pro"
    provider["payment"].update(status="refunded", amount_refunded=299900, refund_status="full")
    assert refund_event(client, "evt_full").status_code == 200
    assert org_for(db, managed).subscription_tier == "Free"
    assert db.query(BillingPayment).one().refunded_at
    provider["payment"].update(status="captured", amount_refunded=0, refund_status=None)
    assert verify(client, headers).status_code == 409
    assert org_for(db, managed).subscription_tier == "Free"


def test_refund_of_previous_invoice_keeps_renewal(client, db, managed, provider):
    headers = login(client)
    assert verify(client, headers).status_code == 200
    old = provider["payment"].copy()
    end = provider["sub"]["current_end"] + 86400
    provider["sub"].update(current_end=end, paid_count=2)
    provider["payment"].update(id="pay_new", invoice_id="inv_new")
    provider["invoice"].update(id="inv_new", payment_id="pay_new", billing_end=end)
    assert verify(client, headers, payment_id="pay_new").status_code == 200
    provider["payment"].update(old, status="refunded", amount_refunded=299900, refund_status="full")
    assert refund_event(client).status_code == 200
    assert org_for(db, managed).subscription_tier == "Pro"
    assert managed.payment_id == "pay_new"


def test_failed_renewal_expires_without_extension(client, db, managed, provider):
    assert verify(client, login(client)).status_code == 200
    paid_until = managed.paid_through
    provider["sub"]["status"] = "pending"
    assert webhook(client, "subscription.pending").status_code == 200
    assert managed.paid_through == paid_until
    managed.paid_through = datetime.now(timezone.utc) - timedelta(seconds=2)
    db.commit()
    assert client.get("/api/v1/auth/organization").json()["subscription_tier"] == "Free"
