import ipaddress

from slowapi import Limiter
from slowapi.util import get_remote_address


def get_client_ip(request) -> str:
    """Use Render's Cloudflare-provided client IP when present.

    Render routes public web-service traffic through Cloudflare, which supplies
    CF-Connecting-IP. Internal health checks may omit it, so retain the socket
    address as a safe fallback. Never trust arbitrary X-Forwarded-For values.
    """
    forwarded_ip = request.headers.get("cf-connecting-ip")
    if forwarded_ip:
        try:
            return str(ipaddress.ip_address(forwarded_ip.strip()))
        except ValueError:
            # A malformed header must not become an attacker-controlled key.
            pass
    return get_remote_address(request)


limiter = Limiter(key_func=get_client_ip)
