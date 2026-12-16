import hashlib
import ipaddress
import json

from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.core.security import decode_token


def get_client_ip(request: Request) -> str:
    """Use Render's Cloudflare-overwritten client IP header when available.

    Do not consume X-Forwarded-For: it may contain client-controlled values.
    Requests proxied through Vercel can still identify Vercel egress here;
    account/session keys are therefore used for login, registration and refresh.
    """
    candidate = request.headers.get("cf-connecting-ip", "").strip()
    if candidate:
        try:
            return str(ipaddress.ip_address(candidate))
        except ValueError:
            pass
    return get_remote_address(request)


def get_auth_email_key(request: Request) -> str:
    """Rate-limit login/registration attempts by normalized account email."""
    body = getattr(request, "_body", b"") or b""
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, AttributeError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}

    email = payload.get("email") or payload.get("owner_email")
    normalized = str(email or "").strip().casefold()
    if not normalized:
        return f"{request.url.path}:ip:{get_client_ip(request)}"

    fingerprint = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    return f"{request.url.path}:email:{fingerprint}"


def get_refresh_token_key(request: Request) -> str:
    """Rate-limit refresh attempts by a one-way fingerprint of the token."""
    token = request.cookies.get("kitcheniq_refresh")
    if not token:
        body = getattr(request, "_body", b"") or b""
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, AttributeError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        token = payload.get("refresh_token")

    if not token:
        return f"{request.url.path}:ip:{get_client_ip(request)}"

    decoded = decode_token(str(token))
    session_id = decoded.get("sid") if decoded and decoded.get("type") == "refresh" else None
    stable_identifier = str(session_id or token)
    fingerprint = hashlib.sha256(stable_identifier.encode("utf-8")).hexdigest()
    return f"{request.url.path}:session:{fingerprint}"


# Render staging and production currently run one instance and one Uvicorn worker.
# Keep the backend dependency-free for this release; move to shared Redis storage
# before enabling multiple instances/workers so counters remain consistent.
limiter = Limiter(
    key_func=get_client_ip,
    storage_uri="memory://",
    headers_enabled=True,
)
