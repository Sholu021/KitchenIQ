import hashlib
import hmac
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.deps import get_db, require_owner
from app.models.billing import BillingSubscription, BillingWebhookEvent
from app.models.models import AuditLog, Organization, User

router = APIRouter(prefix="/billing", tags=["Billing"])

RAZORPAY_API = "https://api.razorpay.com/v1"


class CreateSubscriptionRequest(BaseModel):
    billing_cycle: Literal["monthly", "annual"]


class VerifyPaymentRequest(BaseModel):
    razorpay_payment_id: str
    razorpay_subscription_id: str
    razorpay_signature: str


def _settings():
    key_id = os.getenv("RAZORPAY_KEY_ID")
    key_secret = os.getenv("RAZORPAY_KEY_SECRET")
    webhook_secret = os.getenv("RAZORPAY_WEBHOOK_SECRET")
    monthly_plan = os.getenv("RAZORPAY_PLAN_ID_MONTHLY")
    annual_plan = os.getenv("RAZORPAY_PLAN_ID_ANNUAL")
    if not all([key_id, key_secret, webhook_secret, monthly_plan, annual_plan]):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Live billing is not configured. Configure Razorpay credentials and plan IDs.",
        )
    return key_id, key_secret, webhook_secret, monthly_plan, annual_plan


def _razorpay_request(method: str, path: str, key_id: str, key_secret: str, **kwargs):
    try:
        response = httpx.request(
            method,
            f"{RAZORPAY_API}{path}",
            auth=(key_id, key_secret),
            timeout=20.0,
            **kwargs,
        )
        if response.is_error:
            detail = response.json().get("error", {}).get("description", "Razorpay request failed")
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=detail)
        return response.json()
    except HTTPException:
        raise
    except httpx.HTTPError:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Unable to reach Razorpay. Please try again.",
        )


@router.post("/subscriptions")
def create_subscription(
    req: CreateSubscriptionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_owner),
):
    key_id, key_secret, _, monthly_plan, annual_plan = _settings()
    # Serialize checkout creation per organization. PostgreSQL holds this row lock
    # until commit, so concurrent owners cannot both create a Razorpay subscription.
    org = (
        db.query(Organization)
        .filter(Organization.id == current_user.organization_id)
        .with_for_update()
        .first()
    )
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")
    if org.subscription_tier == "Pro" and org.subscription_status != "trialing":
        raise HTTPException(status_code=400, detail="Organization already has a paid subscription")

    existing = (
        db.query(BillingSubscription)
        .filter(
            BillingSubscription.organization_id == org.id,
            BillingSubscription.status.in_(["created", "authenticated", "active", "pending"]),
        )
        .order_by(BillingSubscription.created_at.desc())
        .first()
    )
    if existing:
        return {
            "key_id": key_id,
            "subscription_id": existing.razorpay_subscription_id,
            "billing_cycle": existing.billing_cycle,
            "tier": existing.tier,
        }

    plan_id = annual_plan if req.billing_cycle == "annual" else monthly_plan
    # Razorpay requires total_count and supports subscriptions for up to 100 years.
    # Use the maximum practical duration so a KitchenIQ Pro subscription does not
    # unexpectedly terminate after 10 years.
    total_count = 100 if req.billing_cycle == "annual" else 1200

    payload = {
        "plan_id": plan_id,
        "total_count": total_count,
        "quantity": 1,
        "customer_notify": 1,
        "notes": {
            "organization_id": str(org.id),
            "user_id": str(current_user.id),
            "tier": "Pro",
            "billing_cycle": req.billing_cycle,
        },
    }
    subscription = _razorpay_request(
        "POST",
        "/subscriptions",
        key_id,
        key_secret,
        json=payload,
    )

    record = BillingSubscription(
        organization_id=org.id,
        user_id=current_user.id,
        tier="Pro",
        billing_cycle=req.billing_cycle,
        razorpay_subscription_id=subscription["id"],
        status=subscription.get("status", "created"),
    )
    db.add(record)
    db.commit()

    return {
        "key_id": key_id,
        "subscription_id": subscription["id"],
        "billing_cycle": req.billing_cycle,
        "tier": "Pro",
    }


@router.post("/subscriptions/verify")
def verify_subscription_payment(
    req: VerifyPaymentRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_owner),
):
    key_id, key_secret, _, _, _ = _settings()
    record = (
        db.query(BillingSubscription)
        .filter(
            BillingSubscription.organization_id == current_user.organization_id,
            BillingSubscription.razorpay_subscription_id == req.razorpay_subscription_id,
        )
        .first()
    )
    if not record:
        raise HTTPException(status_code=404, detail="Billing subscription not found")

    payload = f"{req.razorpay_payment_id}|{record.razorpay_subscription_id}".encode()
    expected = hmac.new(key_secret.encode(), payload, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, req.razorpay_signature):
        raise HTTPException(status_code=400, detail="Payment signature verification failed")

    subscription = _razorpay_request(
        "GET",
        f"/subscriptions/{record.razorpay_subscription_id}",
        key_id,
        key_secret,
    )

    record.payment_id = req.razorpay_payment_id
    record.status = "active"
    record.updated_at = datetime.now(timezone.utc)

    org = db.query(Organization).filter(Organization.id == current_user.organization_id).first()
    org.subscription_tier = "Pro"
    org.subscription_status = "active"
    current_end = subscription.get("current_end")
    if current_end:
        org.subscription_expires_at = datetime.fromtimestamp(current_end, tz=timezone.utc)
    elif record.billing_cycle == "annual":
        org.subscription_expires_at = datetime.now(timezone.utc) + timedelta(days=365)
    else:
        org.subscription_expires_at = datetime.now(timezone.utc) + timedelta(days=30)

    db.add(
        AuditLog(
            organization_id=org.id,
            user_id=current_user.id,
            action="CHANGE_SUBSCRIPTION_PRO",
            entity_type="organization",
            entity_id=org.id,
        )
    )
    db.commit()

    return {"status": "active", "tier": "Pro"}


@router.post("/subscriptions/cancel")
def cancel_subscription(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_owner),
):
    key_id, key_secret, _, _, _ = _settings()
    record = (
        db.query(BillingSubscription)
        .filter(
            BillingSubscription.organization_id == current_user.organization_id,
            BillingSubscription.status.in_(["authenticated", "active", "pending"]),
        )
        .order_by(BillingSubscription.created_at.desc())
        .first()
    )
    if not record:
        raise HTTPException(status_code=404, detail="No active Razorpay subscription found")

    _razorpay_request(
        "POST",
        f"/subscriptions/{record.razorpay_subscription_id}/cancel",
        key_id,
        key_secret,
        json={"cancel_at_cycle_end": 1},
    )
    record.status = "cancelled_pending"
    record.updated_at = datetime.now(timezone.utc)

    db.add(
        AuditLog(
            organization_id=current_user.organization_id,
            user_id=current_user.id,
            action="CANCEL_SUBSCRIPTION",
            entity_type="organization",
            entity_id=current_user.organization_id,
        )
    )
    db.commit()

    return {"status": "cancelled_pending"}


@router.post("/webhook")
async def razorpay_webhook(request: Request, db: Session = Depends(get_db)):
    webhook_secret = os.getenv("RAZORPAY_WEBHOOK_SECRET")
    if not webhook_secret:
        raise HTTPException(status_code=503, detail="Billing webhook is not configured")

    body = await request.body()
    signature = request.headers.get("X-Razorpay-Signature", "")
    expected = hmac.new(webhook_secret.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        # Log only non-sensitive fingerprints. These let us distinguish a
        # wrong secret (including hidden whitespace) from a payload/signature
        # handling issue without exposing credentials or webhook contents.
        logging.getLogger(__name__).warning(
            "Razorpay webhook signature validation failed: "
            "body_bytes=%d signature_present=%s secret_len=%d "
            "secret_sha256=%s expected_sha256=%s signature_sha256=%s body_sha256=%s",
            len(body),
            bool(signature),
            len(webhook_secret),
            hashlib.sha256(webhook_secret.encode()).hexdigest()[:12],
            hashlib.sha256(expected.encode()).hexdigest()[:12],
            hashlib.sha256(signature.encode()).hexdigest()[:12],
            hashlib.sha256(body).hexdigest()[:12],
        )
        raise HTTPException(status_code=400, detail="Invalid webhook signature")

    event = await request.json()
    # Razorpay webhook payloads do not reliably expose a top-level event ID.
    # Use the verified raw request body as a stable idempotency key for retries.
    event_id = event.get("id") or f"razorpay:{hashlib.sha256(body).hexdigest()}"
    provider_created_at = event.get("created_at")
    if not isinstance(provider_created_at, int) or provider_created_at <= 0:
        raise HTTPException(status_code=400, detail="Webhook event timestamp is missing or invalid")
    event_created_at = datetime.fromtimestamp(provider_created_at, tz=timezone.utc)
    subscription = event.get("payload", {}).get("subscription", {}).get("entity", {})
    subscription_id = subscription.get("id")

    # Persist provider time to audit and compare event ordering.
    webhook_event = BillingWebhookEvent(
        event_id=event_id,
        event_name=event_name,
        subscription_id=subscription_id,
        provider_created_at=event_created_at,
        status="received",
    )
    webhook_event = BillingWebhookEvent(
        event_id=event_id,
        event_name=event_name,
        subscription_id=subscription_id,
        status="received",
    )
    try:
        with db.begin_nested():
            db.add(webhook_event)
            db.flush()
    except IntegrityError:
        return {"status": "ok", "duplicate": True}

    if not subscription_id:
        webhook_event.status = "ignored"
        webhook_event.processed_at = datetime.now(timezone.utc)
        db.commit()
        return {"status": "ignored"}

    record = (
        db.query(BillingSubscription)
        .filter(BillingSubscription.razorpay_subscription_id == subscription_id)
        .first()
    )
    if not record:
        # A valid Razorpay delivery can refer to a subscription that
        # KitchenIQ does not own, such as a standalone Test Mode subscription.
        # Acknowledge it without mutating any organization or leaving the
        # webhook event pending.
        webhook_event.status = "ignored"
        webhook_event.processed_at = datetime.now(timezone.utc)
        db.commit()
        return {"status": "ignored"}

    razorpay_status = subscription.get("status", "")
    record.status = razorpay_status
    record.updated_at = datetime.now(timezone.utc)

    org = db.query(Organization).filter(Organization.id == record.organization_id).first()
    if org is None:
        webhook_event.status = "ignored"
        webhook_event.processed_at = datetime.now(timezone.utc)
        db.commit()
        return {"status": "ignored", "reason": "organization_not_found"}

    if event_name == "subscription.activated" or razorpay_status == "active":
        org.subscription_tier = "Pro"
        org.subscription_status = "active"
        org.trial_ends_at = None
        current_end = subscription.get("current_end")
        if current_end:
            org.subscription_expires_at = datetime.fromtimestamp(current_end, tz=timezone.utc)
        elif record.billing_cycle == "annual":
            org.subscription_expires_at = datetime.now(timezone.utc) + timedelta(days=365)
        else:
            org.subscription_expires_at = datetime.now(timezone.utc) + timedelta(days=30)
    elif event_name in {"subscription.halted", "subscription.cancelled", "subscription.expired", "subscription.completed"}:
        org.subscription_tier = "Free"
        org.subscription_status = "active"
        org.subscription_expires_at = None
        org.trial_ends_at = None

    webhook_event.status = "processed"
    webhook_event.processed_at = datetime.now(timezone.utc)
    db.commit()
    return {"status": "ok"}
    record = (
        db.query(BillingSubscription)
        .filter(BillingSubscription.razorpay_subscription_id == subscription_id)
        .with_for_update()
        .first()
    )
    if not record:
        webhook_event.status = "ignored"
        webhook_event.processed_at = datetime.now(timezone.utc)
        db.commit()
        return {"status": "ignored"}

    # Provider timestamps, not delivery time, determine the newest state.
    last_event_at = record.last_webhook_event_at
    if last_event_at is not None:
        if last_event_at.tzinfo is None:
            last_event_at = last_event_at.replace(tzinfo=timezone.utc)
        if event_created_at <= last_event_at:
            webhook_event.status = "ignored_stale"
            webhook_event.processed_at = datetime.now(timezone.utc)
            db.commit()
            return {"status": "ok", "stale": True}

    org = (
        db.query(Organization)
        .filter(Organization.id == record.organization_id)
        .with_for_update()
        .first()
    )
    if org is None:
        webhook_event.status = "ignored"
        webhook_event.processed_at = datetime.now(timezone.utc)
        db.commit()
        return {"status": "ignored", "reason": "organization_not_found"}

    razorpay_status = subscription.get("status", "")
    record.status = razorpay_status or record.status
    record.last_webhook_event_at = event_created_at
    record.updated_at = datetime.now(timezone.utc)

    if event_name in {"subscription.activated", "subscription.charged", "subscription.resumed"}:
        org.subscription_tier = "Pro"
        org.subscription_status = "active"
        org.trial_ends_at = None
        current_end = subscription.get("current_end")
        if current_end:
            org.subscription_expires_at = datetime.fromtimestamp(current_end, tz=timezone.utc)
        elif record.billing_cycle == "annual":
            org.subscription_expires_at = datetime.now(timezone.utc) + timedelta(days=365)
        else:
            org.subscription_expires_at = datetime.now(timezone.utc) + timedelta(days=30)
    elif event_name in {"subscription.halted", "subscription.cancelled", "subscription.expired", "subscription.completed"}:
        org.subscription_tier = "Free"
        org.subscription_status = "active"
        org.subscription_expires_at = None
        org.trial_ends_at = None
    else:
        webhook_event.status = "ignored"
        webhook_event.processed_at = datetime.now(timezone.utc)
        db.commit()
        return {"status": "ignored"}