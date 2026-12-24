import hashlib
import json

from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.core.security import decode_token


def get_client_ip(request: Request) -> str:
    """Return the immediate ASGI peer address; never trust forwarding headers.

    The Render origin is publicly reachable, and the current deployment has
    not established an authenticated proxy boundary for CF-Connecting-IP.
    Therefore forwarded client-IP headers are intentionally ignored. When
    traffic passes through a shared proxy, this is a proxy address rather
    than a verified end-user address; IP-based limits are consequently only
    coarse abuse controls. Account/session keys protect auth endpoints.
    """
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
    token = None
    if not token:
        body = getattr(request, "_body", b"") or b""
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, AttributeError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        token = payload.get("refresh_token") or request.cookies.get("kitcheniq_refresh")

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
)
