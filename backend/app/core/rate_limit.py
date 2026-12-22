import ipaddress

from slowapi import Limiter
from slowapi.util import get_remote_address


def get_client_ip(request) -> str:
    """Return the client IP forwarded by Render, with a safe socket fallback.

    Render documents that public web-service traffic passes through its edge
    proxies and that the real client IP is the first address in
    X-Forwarded-For. Do not use the rightmost address or CF-Connecting-IP here.
    """
    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        # Render places the originating client address first in this list.
        candidate = forwarded_for.split(",", 1)[0].strip()
        try:
            return str(ipaddress.ip_address(candidate))
        except ValueError:
            # Never turn malformed, caller-controlled header content into a key.
            pass
    return get_remote_address(request)


limiter = Limiter(key_func=get_client_ip)
