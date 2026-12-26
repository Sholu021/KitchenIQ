"""Reject unsafe auth settings before serving requests."""
import os

from app.core.rate_limit import _trusted_networks


def validate_auth_settings():
    secure = os.getenv("COOKIE_SECURE", "true").strip().lower()
    same_site = os.getenv("COOKIE_SAMESITE", "lax").strip().lower()
    production = any(os.getenv(name, "").strip().lower() in {"production", "prod"}
                     for name in ("ENVIRONMENT", "APP_ENV", "BILLING_ENVIRONMENT", "ENV")) or (
        os.getenv("RENDER", "").strip().lower() == "true"
    )
    if secure not in {"true", "false"} or same_site not in {"strict", "lax", "none"}:
        raise RuntimeError("Invalid authentication cookie settings")
    if secure != "true" and (production or same_site == "none"):
        raise RuntimeError("Secure cookies required")
    trust = os.getenv("TRUST_RENDER_CF_CLIENT_IP", "").lower()
    if trust not in {"", "true", "false"}:
        raise RuntimeError("Invalid ingress trust setting")
    if trust == "true" and not _trusted_networks(os.getenv("TRUSTED_INGRESS_CIDRS", "")):
        raise RuntimeError("Explicit ingress addresses required")
