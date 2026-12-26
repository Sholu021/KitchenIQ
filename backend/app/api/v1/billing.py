import hashlib
import hmac
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.billing_config import BillingConfig, billing_config
from app.core.billing_entitlement import latest_subscription, sync_entitlement, utc
from app.core.deps import get_db, require_owner
from app.models.billing import BillingPayment, BillingSubscription, BillingWebhookEvent
from app.models.models import AuditLog, Organization, User

router = APIRouter(prefix="/billing", tags=["Billing"])
logger = logging.getLogger(__name__)
WEBHOOK_MAX_BODY_BYTES = 64 * 1024
RAZORPAY_API = "https://api.razorpay.com/v1"
PRICES = {"monthly": 299900, "annual": 2878800}
OPEN_STATUSES = {"created", "authenticated", "active", "pending", "halted", "paused", "cancelled_pending"}
EVENTS = {
    "subscription.authenticated", "subscription.activated", "subscription.charged",
    "subscription.pending", "subscription.halted", "subscription.paused",
    "subscription.resumed", "subscription.cancelled", "subscription.expired",
    "subscription.completed",
}
PROVIDER_STATUSES = {"created", "authenticated", "active", "pending", "halted", "paused", "cancelled", "expired", "completed"}


class CreateSubscriptionRequest(BaseModel):
    billing_cycle: Literal["monthly", "annual"]
    billing_mode: Literal["test", "live"]


class CancelSubscriptionRequest(BaseModel):
    billing_mode: Literal["test", "live"]


class VerifyPaymentRequest(BaseModel):
    razorpay_payment_id: str = Field(pattern=r"^pay_[A-Za-z0-9_]{1,90}$")
    razorpay_subscription_id: str = Field(pattern=r"^sub_[A-Za-z0-9_]{1,90}$")
    razorpay_signature: str = Field(pattern=r"^[a-f0-9]{64}$")


def _valid_id(value, prefix):
    return isinstance(value, str) and re.fullmatch(rf"{prefix}_[A-Za-z0-9_]{{1,90}}", value) is not None


def _razorpay_request(method: str, path: str, key_id: str, key_secret: str, **kwargs):
    try:
        response = httpx.request(method, f"{RAZORPAY_API}{path}", auth=(key_id, key_secret), timeout=20.0, **kwargs)
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("Invalid provider response")
        return data
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "Payment provider unavailable. Please try again.") from None


def _provider(cfg: BillingConfig, method, path, **kwargs):
    return _razorpay_request(method, path, cfg.key_id, cfg.key_secret, **kwargs)


def _lock_org(db, org_id):
    org = db.query(Organization).filter_by(id=org_id).populate_existing().with_for_update().first()
    if not org:
        raise HTTPException(404, "Organization not found")
    return org


def _assert_plan(cfg, cycle):
    plan_id = cfg.plan(cycle)
    plan = _provider(cfg, "GET", f"/plans/{plan_id}")
    item = plan.get("item")
    if not isinstance(item, dict) or not (
        plan.get("id") == plan_id and plan.get("period") == ("yearly" if cycle == "annual" else "monthly")
        and plan.get("interval") == 1 and item.get("currency") == "INR" and item.get("amount") == PRICES[cycle]
    ):
        raise HTTPException(503, "Billing plan is unavailable.")


def _record_valid(record, cfg):
    return (
        record.billing_mode == cfg.mode
        and record.billing_cycle in PRICES
        and record.provider_plan_id == cfg.plan(record.billing_cycle)
        and record.amount_paise == PRICES[record.billing_cycle]
        and record.currency == "INR"
    )


def _subscription(cfg, record):
    if not _record_valid(record, cfg) or not _valid_id(record.razorpay_subscription_id, "sub"):
        raise HTTPException(409, "Subscription requires reconciliation.")
    sub = _provider(cfg, "GET", f"/subscriptions/{record.razorpay_subscription_id}")
    notes = sub.get("notes")
    if not isinstance(notes, dict) or not (
        sub.get("id") == record.razorpay_subscription_id
        and sub.get("plan_id") == record.provider_plan_id
        and str(notes.get("organization_id")) == str(record.organization_id)
        and notes.get("billing_cycle") == record.billing_cycle
        and sub.get("quantity") == 1
        and sub.get("status") in PROVIDER_STATUSES
    ):
        raise HTTPException(409, "Subscription requires reconciliation.")
    return sub


def _timestamp(value):
    if type(value) is not int or value <= 0:
        return None
    try:
        return datetime.fromtimestamp(value, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def _verify_charge(cfg, record, sub, payment_id):
    """Return (invoice id, paid-through date) only for the current fully paid cycle."""
    if not _valid_id(payment_id, "pay") or sub.get("status") not in {"active", "completed"}:
        return None
    payment = _provider(cfg, "GET", f"/payments/{payment_id}")
    invoice_id = payment.get("invoice_id")
    if not (
        payment.get("id") == payment_id and payment.get("status") == "captured"
        and payment.get("captured") is True and payment.get("amount_refunded") == 0
        and payment.get("currency") == record.currency and payment.get("amount") == record.amount_paise
        and _valid_id(invoice_id, "inv")
    ):
        return None
    invoice = _provider(cfg, "GET", f"/invoices/{invoice_id}")
    start = _timestamp(invoice.get("billing_start"))
    end = _timestamp(invoice.get("billing_end"))
    now = datetime.now(timezone.utc)
    if not (
        invoice.get("id") == invoice_id and invoice.get("subscription_id") == record.razorpay_subscription_id
        and invoice.get("payment_id") == payment_id and invoice.get("status") == "paid"
        and invoice.get("currency") == record.currency and invoice.get("amount") == record.amount_paise
        and invoice.get("amount_paid") == record.amount_paise and invoice.get("amount_due") == 0
        and start and end and start <= now < end
        and invoice.get("billing_start") == sub.get("current_start")
        and invoice.get("billing_end") == sub.get("current_end")
        and type(sub.get("paid_count")) is int and sub["paid_count"] > 0
    ):
        return None
    return invoice_id, end


def _record_charge(db, org, record, payment_id, charge):
    invoice_id, end = charge
    existing = (
        db.query(BillingPayment).filter(
            BillingPayment.billing_mode == record.billing_mode,
            (BillingPayment.provider_payment_id == payment_id) | (BillingPayment.provider_invoice_id == invoice_id),
        ).first()
    )
    if existing:
        if (
            existing.refunded_at is not None or existing.subscription_id != record.id or existing.provider_payment_id != payment_id
            or existing.provider_invoice_id != invoice_id or utc(existing.paid_through) != end
        ):
            raise HTTPException(409, "Payment requires reconciliation.")
    else:
        try:
            db.add(BillingPayment(
                subscription_id=record.id, billing_mode=record.billing_mode,
                provider_payment_id=payment_id, provider_invoice_id=invoice_id,
                amount_paise=record.amount_paise, currency=record.currency, paid_through=end,
            ))
            db.flush()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "Payment requires reconciliation.") from None
    if record.paid_through is None or end > utc(record.paid_through):
        record.paid_through = end
        record.payment_id = payment_id
    return sync_entitlement(org, record)


def _checkout(cfg, record):
    return {
        "key_id": cfg.key_id, "subscription_id": record.razorpay_subscription_id,
        "billing_cycle": record.billing_cycle, "tier": record.tier,
        "amount_paise": record.amount_paise, "currency": record.currency,
        "billing_mode": cfg.mode,
    }


@router.post("/subscriptions")
def create_subscription(req: CreateSubscriptionRequest, db: Session = Depends(get_db), current_user: User = Depends(require_owner)):
    cfg = billing_config()
    if req.billing_mode != cfg.mode:
        raise HTTPException(409, "Checkout environment mismatch.")
    org = _lock_org(db, current_user.organization_id)
    existing = latest_subscription(db, org.id, cfg.mode)
    if org.subscription_tier == "Pro" and org.subscription_status != "trialing":
        raise HTTPException(400, "Organization already has a paid subscription")
    # Never guess a legacy row's mode or create another potentially billable mandate.
    legacy = db.query(BillingSubscription).filter(
        BillingSubscription.organization_id == org.id,
        BillingSubscription.billing_mode.is_(None),
        BillingSubscription.status.in_(OPEN_STATUSES),
    ).first()
    if legacy:
        raise HTTPException(409, "Subscription requires reconciliation.")
    if existing and existing.status in OPEN_STATUSES:
        if existing.billing_cycle != req.billing_cycle:
            raise HTTPException(409, "An existing checkout uses a different billing cycle")
        if not _record_valid(existing, cfg) or existing.status != "created":
            raise HTTPException(409, "An existing subscription is being processed. Check billing status before retrying.")
        sub = _subscription(cfg, existing)
        if sub["status"] != "created":
            existing.status = sub["status"]
            db.commit()
            raise HTTPException(409, "An existing subscription is being processed. Check billing status before retrying.")
        return _checkout(cfg, existing)

    _assert_plan(cfg, req.billing_cycle)
    plan_id = cfg.plan(req.billing_cycle)
    payload = {
        "plan_id": plan_id, "total_count": 100 if req.billing_cycle == "annual" else 1200,
        "quantity": 1, "customer_notify": 1,
        "notes": {"organization_id": str(org.id), "user_id": str(current_user.id), "tier": "Pro", "billing_cycle": req.billing_cycle},
    }
    sub = _provider(cfg, "POST", "/subscriptions", json=payload)
    if not (_valid_id(sub.get("id"), "sub") and sub.get("plan_id") == plan_id and sub.get("status") == "created"):
        raise HTTPException(502, "Subscription requires reconciliation.")
    record = BillingSubscription(
        organization_id=org.id, user_id=current_user.id, tier="Pro", billing_cycle=req.billing_cycle,
        razorpay_subscription_id=sub["id"], status="created", billing_mode=cfg.mode,
        provider_plan_id=plan_id, amount_paise=PRICES[req.billing_cycle], currency="INR",
    )
    db.add(record)
    db.commit()
    return _checkout(cfg, record)


@router.post("/subscriptions/verify")
def verify_subscription_payment(req: VerifyPaymentRequest, response: Response, db: Session = Depends(get_db), current_user: User = Depends(require_owner)):
    cfg = billing_config()
    org = _lock_org(db, current_user.organization_id)
    record = latest_subscription(db, org.id, cfg.mode)
    if not record or record.razorpay_subscription_id != req.razorpay_subscription_id:
        raise HTTPException(404, "Billing subscription not found")
    expected = hmac.new(cfg.key_secret.encode(), f"{req.razorpay_payment_id}|{record.razorpay_subscription_id}".encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, req.razorpay_signature):
        raise HTTPException(400, "Payment signature verification failed")
    sub = _subscription(cfg, record)
    charge = _verify_charge(cfg, record, sub, req.razorpay_payment_id)
    if record.status != "cancelled_pending" or sub["status"] in {"cancelled", "completed", "expired"}:
        record.status = sub["status"]
    if not charge:
        db.commit()
        response.status_code = 202
        return {"status": "pending", "tier": org.subscription_tier}
    was_paid = utc(record.paid_through)
    active = _record_charge(db, org, record, req.razorpay_payment_id, charge)
    if active and (was_paid is None or utc(record.paid_through) > was_paid):
        db.add(AuditLog(organization_id=org.id, user_id=current_user.id, action="CHANGE_SUBSCRIPTION_PRO", entity_type="organization", entity_id=org.id))
    db.commit()
    return {"status": "active" if active else "pending", "tier": org.subscription_tier}


@router.post("/subscriptions/cancel")
def cancel_subscription(req: CancelSubscriptionRequest, db: Session = Depends(get_db), current_user: User = Depends(require_owner)):
    cfg = billing_config()
    if req.billing_mode != cfg.mode:
        raise HTTPException(409, "Checkout environment mismatch.")
    org = _lock_org(db, current_user.organization_id)
    record = latest_subscription(db, org.id, cfg.mode)
    if not record or record.status not in OPEN_STATUSES or not _record_valid(record, cfg):
        raise HTTPException(404, "No active Razorpay subscription found")
    if record.status == "cancelled_pending":
        return {"status": "cancelled_pending"}
    sub = _subscription(cfg, record)
    if sub["status"] in {"cancelled", "expired", "completed"}:
        record.status = sub["status"]
        db.commit()
        return {"status": sub["status"]}
    result = _provider(cfg, "POST", f"/subscriptions/{record.razorpay_subscription_id}/cancel", json={"cancel_at_cycle_end": 1})
    if result.get("id") != record.razorpay_subscription_id or result.get("status") not in PROVIDER_STATUSES:
        raise HTTPException(502, "Cancellation requires reconciliation.")
    record.status = "cancelled" if result.get("status") == "cancelled" else "cancelled_pending"
    db.add(AuditLog(organization_id=org.id, user_id=current_user.id, action="CANCEL_SUBSCRIPTION", entity_type="organization", entity_id=org.id))
    db.commit()
    return {"status": record.status}


def _entity(event, key):
    payload = event.get("payload")
    container = payload.get(key) if isinstance(payload, dict) else None
    entity = container.get("entity") if isinstance(container, dict) else None
    return entity if isinstance(entity, dict) else {}


@router.post("/webhook")
async def razorpay_webhook(request: Request, db: Session = Depends(get_db)):
    cfg = billing_config()
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            declared_length = int(content_length)
        except ValueError:
            raise HTTPException(400, "Invalid Content-Length") from None
        if declared_length < 0 or declared_length > WEBHOOK_MAX_BODY_BYTES:
            raise HTTPException(413, "Webhook payload too large")
    chunks, total_bytes = [], 0
    async for chunk in request.stream():
        total_bytes += len(chunk)
        if total_bytes > WEBHOOK_MAX_BODY_BYTES:
            raise HTTPException(413, "Webhook payload too large")
        chunks.append(chunk)
    body = b"".join(chunks)
    expected = hmac.new(cfg.webhook_secret.encode(), body, hashlib.sha256).hexdigest()
    signature = request.headers.get("X-Razorpay-Signature", "")
    if not re.fullmatch(r"[a-f0-9]{64}", signature) or not hmac.compare_digest(expected, signature):
        raise HTTPException(400, "Invalid webhook signature")
    try:
        event = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(400, "Invalid webhook JSON") from None
    if not isinstance(event, dict):
        raise HTTPException(400, "Invalid webhook JSON")
    event_time = _timestamp(event.get("created_at"))
    if not event_time or event_time > datetime.now(timezone.utc) + timedelta(minutes=5):
        raise HTTPException(400, "Webhook event timestamp is missing or invalid")
    name = event.get("event")
    if not isinstance(name, str) or not name or len(name) > 100:
        raise HTTPException(400, "Invalid webhook event")
    digest = hashlib.sha256(cfg.mode.encode() + b":" + body).hexdigest()
    event_id = request.headers.get("X-Razorpay-Event-Id") or event.get("id") or digest
    if not isinstance(event_id, str) or not re.fullmatch(r"[A-Za-z0-9_:-]{1,90}", event_id):
        raise HTTPException(400, "Invalid webhook event ID")
    scoped_id = f"{cfg.mode}:{event_id}"
    sub_id = _entity(event, "subscription").get("id")
    if sub_id is not None and not _valid_id(sub_id, "sub"):
        raise HTTPException(400, "Invalid subscription ID")

    existing = db.query(BillingWebhookEvent).filter(
        (BillingWebhookEvent.event_id == scoped_id) | (BillingWebhookEvent.body_digest == digest)
    ).first()
    if existing:
        if existing.body_digest != digest:
            raise HTTPException(409, "Webhook event requires reconciliation.")
        return {"status": "ok", "duplicate": True}
    entry = BillingWebhookEvent(event_id=scoped_id, body_digest=digest, event_name=name,
                                subscription_id=sub_id, provider_created_at=event_time, status="received")
    try:
        db.add(entry)
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = db.query(BillingWebhookEvent).filter_by(body_digest=digest).first()
        if existing:
            return {"status": "ok", "duplicate": True}
        raise HTTPException(409, "Webhook event requires reconciliation.") from None

    def finish(outcome, result):
        entry.status = outcome
        entry.processed_at = datetime.now(timezone.utc)
        db.commit()
        return result

    if name in {"refund.processed", "payment.refunded"}:
        try:
            payment_id = _entity(event, "refund").get("payment_id") or _entity(event, "payment").get("id")
            if not _valid_id(payment_id, "pay"):
                raise HTTPException(400, "Invalid refund payment")
            ledger = db.query(BillingPayment).filter_by(
                billing_mode=cfg.mode, provider_payment_id=payment_id,
            ).first()
            if ledger is None:
                # A charge may still be committing. Leave this event retryable.
                raise HTTPException(503, "Refund reconciliation pending.")
            target = db.query(BillingSubscription).filter_by(id=ledger.subscription_id, billing_mode=cfg.mode).one()
            org = _lock_org(db, target.organization_id)
            db.refresh(ledger)
            db.refresh(target)
            if ledger.refunded_at is not None:
                return finish("processed", {"status": "ok", "duplicate": True})
            payment = _provider(cfg, "GET", f"/payments/{payment_id}")
            amount = payment.get("amount_refunded")
            if not (
                payment.get("id") == payment_id and payment.get("invoice_id") == ledger.provider_invoice_id
                and payment.get("amount") == ledger.amount_paise and payment.get("currency") == ledger.currency
                and type(amount) is int and 0 < amount <= ledger.amount_paise
            ):
                raise HTTPException(503, "Refund reconciliation pending.")
            if amount < ledger.amount_paise:
                return finish("partial_refund", {"status": "review"})
            if payment.get("status") != "refunded" or payment.get("refund_status") != "full":
                raise HTTPException(503, "Refund reconciliation pending.")
            ledger.refunded_at = datetime.now(timezone.utc)
            if target.payment_id == payment_id:
                target.paid_through = None
                current = latest_subscription(db, org.id, cfg.mode)
                if current and current.id == target.id:
                    current.paid_through = None
                    sync_entitlement(org, current)
            return finish("refunded", {"status": "ok"})
        except Exception:
            db.rollback()
            raise

    if name not in EVENTS or not sub_id:
        return finish("ignored", {"status": "ignored"})
    target = db.query(BillingSubscription).filter_by(razorpay_subscription_id=sub_id, billing_mode=cfg.mode).first()
    if not target:
        return finish("ignored", {"status": "ignored"})
    org = _lock_org(db, target.organization_id)
    record = latest_subscription(db, org.id, cfg.mode)
    if record is None or record.id != target.id:
        return finish("ignored_stale", {"status": "ok", "stale": True})
    delayed = record.last_webhook_event_at and event_time < utc(record.last_webhook_event_at)
    if delayed and name != "subscription.charged":
        return finish("ignored_stale", {"status": "ok", "stale": True})
    # Never derive entitlement from a signed event alone. Fetch current provider records.
    try:
        sub = _subscription(cfg, record)
        payment_id = _entity(event, "payment").get("id")
        charge = _verify_charge(cfg, record, sub, payment_id) if payment_id else None
        if name == "subscription.charged" and not charge:
            # Provider may be eventually consistent; leave event retryable.
            raise HTTPException(503, "Payment reconciliation pending.")
        if charge:
            _record_charge(db, org, record, payment_id, charge)
            if delayed:
                return finish("processed", {"status": "ok", "delayed": True})
        else:
            sync_entitlement(org, record)
        if record.status != "cancelled_pending" or sub["status"] in {"cancelled", "completed", "expired"}:
            record.status = sub["status"]
        record.last_webhook_event_at = event_time
        return finish("processed", {"status": "ok"})
    except Exception:
        db.rollback()
        raise
