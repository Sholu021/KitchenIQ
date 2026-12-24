import hashlib
import hmac
import json
from datetime import timezone

from app.models.billing import BillingSubscription
from app.models.models import Organization


def _signed_payload(payload: dict, secret: str) -> tuple[str, str]:
    body = json.dumps(payload, separators=(",", ":")).encode()
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return body.decode(), signature


def test_webhook_rejects_invalid_signature(client, monkeypatch):
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", "test-secret")

    response = client.post(
        "/api/v1/billing/webhook",
        content="{}",
        headers={"X-Razorpay-Signature": "invalid"},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid webhook signature"


def test_webhook_activates_subscription_and_is_idempotent(
    client, db, seed_test_data, monkeypatch
):
    secret = "test-secret"
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", secret)

    org = db.query(Organization).filter(
        Organization.id == seed_test_data["org_a_id"]
    ).first()
    subscription_id = "sub_test_123"

    db.add(
        BillingSubscription(
            organization_id=org.id,
            user_id=seed_test_data["owner_a"].id,
            tier="Pro",
            billing_cycle="monthly",
            razorpay_subscription_id=subscription_id,
            status="created",
        )
    )
    db.commit()

    payload = {
        "id": "evt_test_123", "created_at": 1900000000,
        "event": "subscription.activated",
        "payload": {
            "subscription": {
                "entity": {
                    "id": subscription_id,
                    "status": "active",
                    "current_end": 1790000000,
                }
            }
        },
    }
    body, signature = _signed_payload(payload, secret)

    response = client.post(
        "/api/v1/billing/webhook",
        content=body,
        headers={"X-Razorpay-Signature": signature},
    )

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}

    db.refresh(org)
    assert org.subscription_tier == "Pro"
    assert org.subscription_status == "active"
    assert org.subscription_expires_at is not None

    duplicate = client.post(
        "/api/v1/billing/webhook",
        content=body,
        headers={"X-Razorpay-Signature": signature},
    )

    assert duplicate.status_code == 200
    assert duplicate.json() == {"status": "ok", "duplicate": True}


def test_webhook_halted_returns_organization_to_free(
    client, db, seed_test_data, monkeypatch
):
    secret = "test-secret"
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", secret)

    org = db.query(Organization).filter(
        Organization.id == seed_test_data["org_a_id"]
    ).first()
    org.subscription_tier = "Pro"
    org.subscription_status = "active"
    db.add(
        BillingSubscription(
            organization_id=org.id,
            user_id=seed_test_data["owner_a"].id,
            tier="Pro",
            billing_cycle="monthly",
            razorpay_subscription_id="sub_test_halted",
            status="active",
        )
    )
    db.commit()

    payload = {
        "id": "evt_test_halted", "created_at": 1900000000,
        "event": "subscription.halted",
        "payload": {
            "subscription": {
                "entity": {
                    "id": "sub_test_halted",
                    "status": "halted",
                }
            }
        },
    }
    body, signature = _signed_payload(payload, secret)

    response = client.post(
        "/api/v1/billing/webhook",
        content=body,
        headers={"X-Razorpay-Signature": signature},
    )

    assert response.status_code == 200

    db.refresh(org)
    assert org.subscription_tier == "Free"
    assert org.subscription_status == "active"
    assert org.subscription_expires_at is None


def test_webhook_accepts_valid_signature_for_unknown_subscription(
    client, db, monkeypatch
):
    secret = "test-secret"
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", secret)

    payload = {
        "id": "evt_unknown_subscription", "created_at": 1900000000,
        "event": "subscription.activated",
        "payload": {
            "subscription": {
                "entity": {
                    "id": "sub_standalone_razorpay_test",
                    "status": "active",
                }
            }
        },
    }
    body, signature = _signed_payload(payload, secret)

    response = client.post(
        "/api/v1/billing/webhook",
        content=body,
        headers={"X-Razorpay-Signature": signature},
    )

    assert response.status_code == 200
    assert response.json() == {"status": "ignored"}



def test_create_subscription_reuses_created_checkout(
    client, db, seed_test_data, monkeypatch
):
    """A newly created Razorpay checkout is pending even before authentication."""
    from app.models.billing import BillingSubscription
    from app.models.models import Organization
    from app.api.v1 import billing

    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_key")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", "rzp_test_secret")
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", "webhook-secret")
    monkeypatch.setenv("RAZORPAY_PLAN_ID_MONTHLY", "plan_monthly")
    monkeypatch.setenv("RAZORPAY_PLAN_ID_ANNUAL", "plan_annual")

    calls = []

    def fake_razorpay_request(method, path, key_id, key_secret, **kwargs):
        calls.append((method, path, kwargs))
        return {"id": "sub_created_once", "status": "created"}

    monkeypatch.setattr(billing, "_razorpay_request", fake_razorpay_request)

    login = client.post(
        "/api/v1/auth/login",
        json={"email": "owner_a@test.com", "password": "testpass"},
    )
    assert login.status_code == 200
    headers = {"X-CSRF-Token": login.cookies["kitcheniq_csrf"]}

    first = client.post(
        "/api/v1/billing/subscriptions",
        json={"billing_cycle": "monthly"},
        headers=headers,
    )
    second = client.post(
        "/api/v1/billing/subscriptions",
        json={"billing_cycle": "annual"},
        headers=headers,
    )

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json()["subscription_id"] == "sub_created_once"
    assert second.json()["subscription_id"] == "sub_created_once"
    assert second.json()["billing_cycle"] == "monthly"
    assert len(calls) == 1
    records = (
        db.query(BillingSubscription)
        .filter(BillingSubscription.organization_id == seed_test_data["org_a_id"])
        .all()
    )
    assert len(records) == 1
    assert records[0].status == "created"

def test_webhook_ignores_older_event_after_newer_event(client, db, seed_test_data, monkeypatch):
    secret = "test-secret"
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", secret)
    org = db.query(Organization).filter(Organization.id == seed_test_data["org_a_id"]).first()
    subscription_id = "sub_ordered_events"
    db.add(BillingSubscription(organization_id=org.id, user_id=seed_test_data["owner_a"].id, tier="Pro", billing_cycle="monthly", razorpay_subscription_id=subscription_id, status="created"))
    db.commit()

    def send(event_id, event_name, status, created_at):
        payload = {"id": event_id, "created_at": created_at, "event": event_name, "payload": {"subscription": {"entity": {"id": subscription_id, "status": status, "current_end": 1790000000}}}}
        body, signature = _signed_payload(payload, secret)
        return client.post("/api/v1/billing/webhook", content=body, headers={"X-Razorpay-Signature": signature})

    newer = send("evt_newer", "subscription.activated", "active", 2000000000)
    assert newer.status_code == 200
    db.refresh(org)
    assert org.subscription_tier == "Pro"

    older = send("evt_older", "subscription.cancelled", "cancelled", 1999999900)
    assert older.status_code == 200
    assert older.json() == {"status": "ok", "stale": True}
    db.refresh(org)
    assert org.subscription_tier == "Pro"
    record = db.query(BillingSubscription).filter(BillingSubscription.razorpay_subscription_id == subscription_id).first()
    assert record.status == "active"
    stored_event_at = record.last_webhook_event_at
    assert stored_event_at is not None
    if stored_event_at.tzinfo is None:
        stored_event_at = stored_event_at.replace(tzinfo=timezone.utc)
    assert stored_event_at.timestamp() == 2000000000


def test_webhook_rejects_missing_provider_timestamp(client, monkeypatch):
    secret = "test-secret"
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", secret)
    payload = {"id": "evt_without_timestamp", "event": "subscription.activated", "payload": {"subscription": {"entity": {"id": "sub_x", "status": "active"}}}}
    body, signature = _signed_payload(payload, secret)
    response = client.post("/api/v1/billing/webhook", content=body, headers={"X-Razorpay-Signature": signature})
    assert response.status_code == 400
    assert response.json()["detail"] == "Webhook event timestamp is missing or invalid"


def test_webhook_rejects_oversized_content_length(client, monkeypatch):
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", "test-secret")
    response = client.post(
        "/api/v1/billing/webhook",
        content=b"{}",
        headers={
            "X-Razorpay-Signature": "irrelevant",
            "Content-Length": str(64 * 1024 + 1),
        },
    )
    assert response.status_code == 413
    assert response.json()["detail"] == "Webhook payload too large"


def test_webhook_rejects_invalid_json_after_valid_signature(client, monkeypatch):
    secret = "test-secret"
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", secret)
    body = b"{not-json"
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    response = client.post(
        "/api/v1/billing/webhook",
        content=body,
        headers={"X-Razorpay-Signature": signature},
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid webhook JSON"
