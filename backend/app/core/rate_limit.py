import hashlib
import json
import os
from ipaddress import ip_address, ip_network

from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.core.security import decode_token


def get_client_ip(request: Request) -> str:
    """Trust Cloudflare identity only on explicitly configured ingress peers.

    Enable only after verifying provider header sanitization and all ingress
    paths. CIDRs must identify trusted proxies, not arbitrary private networks.
    Invalid or ambiguous configuration/header values fall back to the peer.
    """
    peer = get_remote_address(request)
    if os.getenv("TRUST_RENDER_CF_CLIENT_IP", "").lower() != "true":
        return peer
    try:
        networks = [
            ip_network(value.strip(), strict=True)
            for value in os.getenv("TRUSTED_INGRESS_CIDRS", "").split(",")
            if value.strip()
        ]
        if not networks or any(network.prefixlen == 0 for network in networks):
            return peer
        if not any(ip_address(peer) in network for network in networks):
            return peer
        values = request.headers.getlist("cf-connecting-ip")
        if len(values) != 1 or "%" in values[0]:
            return peer
        client = ip_address(values[0])
        if getattr(client, "ipv4_mapped", None):
            client = client.ipv4_mapped
        if not client.is_global or client.is_multicast:
            return peer
        return str(client)
    except ValueError:
        return peer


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
limiter = Limiter(
    key_func=get_client_ip,
    storage_uri="memory://",
)
