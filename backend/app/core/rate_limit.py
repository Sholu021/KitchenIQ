import hashlib
import json
import os
import logging
from functools import lru_cache
from ipaddress import ip_address, ip_network

from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.core.security import decode_token
from app.core.postgres_rate_limit import PostgresRateLimitStorage


logger = logging.getLogger(__name__)


@lru_cache(maxsize=8)
def _trusted_networks(raw: str):
    try:
        networks = tuple(ip_network(value.strip(), strict=True)
                         for value in raw.split(",") if value.strip())
        # Require individually verified proxy addresses, not broad networks.
        if not networks or any(n.prefixlen != n.max_prefixlen for n in networks):
            return ()
        return networks
    except ValueError:
        return ()


def _client_identity(request: Request):
    peer = get_remote_address(request)
    if os.getenv("TRUST_RENDER_CF_CLIENT_IP", "").lower() != "true":
        return False, peer
    try:
        networks = _trusted_networks(os.getenv("TRUSTED_INGRESS_CIDRS", ""))
        if not any(ip_address(peer) in network for network in networks):
            return False, peer
        values = request.headers.getlist("cf-connecting-ip")
        if len(values) != 1 or "%" in values[0]:
            return False, peer
        client = ip_address(values[0])
        if getattr(client, "ipv4_mapped", None):
            client = client.ipv4_mapped
        if not client.is_global or client.is_multicast:
            return False, peer
        return True, str(client)
    except ValueError:
        return False, peer


def get_client_ip(request: Request) -> str:
    return _client_identity(request)[1]


def get_network_key(request: Request) -> str:
    verified, address = _client_identity(request)
    return ("verified:" if verified else "fallback:") + address


def registration_network_limit(key: str) -> str:
    return "5/hour" if key.startswith("verified:") else "10/hour"


def login_network_limit(key: str) -> str:
    return "20/minute" if key.startswith("verified:") else "40/minute"


def demo_network_limit(key: str) -> str:
    return "10/minute;120/hour" if key.startswith("verified:") else "20/minute;240/hour"


def refresh_network_limit(key: str) -> str:
    return "30/minute" if key.startswith("verified:") else "60/minute"


def log_auth_throttle(request: Request) -> None:
    # Fixed route labels only; never log identity, headers, tokens or email.
    route = request.url.path
    if route in {"/api/v1/auth/register", "/api/v1/auth/login",
                 "/api/v1/auth/demo", "/api/v1/auth/refresh"}:
        logger.warning("auth_throttle route=%s identity_mode=%s", route,
                       "verified" if _client_identity(request)[0] else "fallback")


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
def _storage_uri():
    mode = os.getenv("AUTH_RATE_LIMIT_STORAGE", "memory")
    if mode == "memory":
        return "memory://"
    if mode == "postgres":
        return "kitcheniq-postgres://"
    raise RuntimeError("Invalid AUTH_RATE_LIMIT_STORAGE")


limiter = Limiter(
    key_func=get_client_ip,
    storage_uri=_storage_uri(),
    swallow_errors=False,
    in_memory_fallback_enabled=False,
)
