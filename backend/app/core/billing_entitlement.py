"""Paid access is derived from an independently verified payment period."""

import os
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models.billing import BillingSubscription
from app.models.models import Organization


def utc(value):
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def environment_mode():
    environment = os.getenv("BILLING_ENVIRONMENT", "")
    if environment == "production":
        return "live"
    if environment in {"local", "staging", "ci"}:
        return "test"
    return None


def latest_subscription(db: Session, org_id: int, mode: str):
    return (
        db.query(BillingSubscription)
        .filter_by(organization_id=org_id, billing_mode=mode)
        .order_by(BillingSubscription.id.desc())
        .populate_existing()
        .first()
    )


def sync_entitlement(org: Organization, record: BillingSubscription | None, now=None):
    now = now or datetime.now(timezone.utc)
    paid_through = utc(record.paid_through) if record and record.billing_mode == environment_mode() else None
    if paid_through and paid_through > now:
        org.subscription_tier = "Pro"
        org.subscription_status = "active"
        org.subscription_expires_at = paid_through
        org.trial_ends_at = None
        return True
    if org.subscription_status == "trialing" and utc(org.trial_ends_at) and utc(org.trial_ends_at) > now:
        return False
    org.subscription_tier = "Free"
    org.subscription_status = "active"
    org.subscription_expires_at = None
    org.trial_ends_at = None
    return False
