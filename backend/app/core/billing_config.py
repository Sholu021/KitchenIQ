"""Explicit opt-in billing configuration; never log provider credentials."""
import os
import re
from dataclasses import dataclass

from fastapi import HTTPException


@dataclass(frozen=True)
class BillingConfig:
    mode: str
    key_id: str
    key_secret: str
    webhook_secret: str
    monthly_plan: str
    annual_plan: str

    def plan(self, cycle: str) -> str:
        return self.annual_plan if cycle == "annual" else self.monthly_plan


def billing_config() -> BillingConfig:
    mode = os.getenv("BILLING_MODE", "disabled")
    environment = os.getenv("BILLING_ENVIRONMENT", "")
    # A deployment must explicitly declare its role; live keys cannot run in
    # staging and test keys cannot run in production.
    allowed = (mode == "test" and environment in {"local", "staging", "ci"}) or (
        mode == "live" and environment == "production"
    )
    if not allowed:
        raise HTTPException(503, "Billing is unavailable.")

    values = [os.getenv(name, "") for name in (
        "RAZORPAY_KEY_ID", "RAZORPAY_KEY_SECRET", "RAZORPAY_WEBHOOK_SECRET",
        "RAZORPAY_PLAN_ID_MONTHLY", "RAZORPAY_PLAN_ID_ANNUAL",
    )]
    key, secret, webhook, monthly, annual = values
    if (
        not all(v and v == v.strip() for v in values)
        or not re.fullmatch(rf"rzp_{mode}_[A-Za-z0-9]+", key)
        or not all(re.fullmatch(r"plan_[A-Za-z0-9_]+", p) for p in (monthly, annual))
        or monthly == annual
        or secret == webhook
    ):
        raise HTTPException(503, "Billing is unavailable.")
    return BillingConfig(mode, *values)
