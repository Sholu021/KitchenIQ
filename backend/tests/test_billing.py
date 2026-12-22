import hashlib
import hmac
import json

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
        "id": "evt_test_123",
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
        "id": "evt_test_halted",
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
        "id": "evt_unknown_subscription",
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
    headers = {"Authorization": f"Bearer {login.cookies['kitcheniq_access']}"}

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
