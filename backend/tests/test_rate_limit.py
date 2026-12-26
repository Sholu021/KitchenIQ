import pytest
from starlette.requests import Request

from app.core.rate_limit import get_client_ip


def make_request(headers=None, client=("10.0.0.5", 12345)):
    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": "GET",
            "scheme": "https",
            "path": "/",
            "raw_path": b"/",
            "query_string": b"",
            "headers": [
                (key.lower().encode("latin-1"), value.encode("latin-1"))
                for key, value in (headers or {}).items()
            ],
            "client": client,
            "server": ("testserver", 443),
        }
    )


def test_ignores_unverified_render_forwarded_for_address():
    request = make_request({"X-Forwarded-For": "203.0.113.8, 10.0.0.1"})
    assert get_client_ip(request) == "10.0.0.5"


def test_ignores_invalid_forwarded_for_and_falls_back_to_socket():
    request = make_request({"X-Forwarded-For": "not-an-ip"})
    assert get_client_ip(request) == "10.0.0.5"


def test_ignores_cloudflare_header_and_uses_socket_without_render_header():
    request = make_request({"CF-Connecting-IP": "203.0.113.8"})
    assert get_client_ip(request) == "10.0.0.5"


def test_refresh_key_uses_cookie_when_body_is_empty():
    from app.core.rate_limit import get_refresh_token_key

    cookie_request = make_request({"Cookie": "kitcheniq_refresh=synthetic-token"})
    body_request = make_request()
    body_request._body = b'{"refresh_token":"synthetic-token"}'
    assert get_refresh_token_key(cookie_request) == get_refresh_token_key(body_request)


def test_refresh_key_prefers_explicit_body_over_cookie():
    from app.core.rate_limit import get_refresh_token_key

    request = make_request({"Cookie": "kitcheniq_refresh=other-token"})
    request._body = b'{"refresh_token":"synthetic-token"}'
    expected = make_request()
    expected._body = request._body
    assert get_refresh_token_key(request) == get_refresh_token_key(expected)


@pytest.fixture
def trusted_ingress(monkeypatch):
    monkeypatch.setenv("TRUST_RENDER_CF_CLIENT_IP", "true")
    monkeypatch.setenv("TRUSTED_INGRESS_CIDRS", "10.0.0.5/32")


def test_trusted_ingress_disabled_by_default(monkeypatch):
    monkeypatch.delenv("TRUST_RENDER_CF_CLIENT_IP", raising=False)
    monkeypatch.setenv("TRUSTED_INGRESS_CIDRS", "10.0.0.5/32")
    assert get_client_ip(make_request({"CF-Connecting-IP": "8.8.8.8"})) == "10.0.0.5"


@pytest.mark.parametrize("address,expected", [
    ("8.8.8.8", "8.8.8.8"),
    ("2606:4700:4700::1111", "2606:4700:4700::1111"),
    ("::ffff:8.8.8.8", "8.8.8.8"),
    ("bad", "10.0.0.5"),
    ("8.8.8.8, 1.1.1.1", "10.0.0.5"),
    ("127.0.0.1", "10.0.0.5"),
    ("224.0.0.1", "10.0.0.5"),
    ("fe80::1%eth0", "10.0.0.5"),
])
def test_trusted_ingress_address_validation(trusted_ingress, address, expected):
    assert get_client_ip(make_request({"CF-Connecting-IP": address,
                                       "X-Forwarded-For": "1.1.1.1"})) == expected


def test_untrusted_peer_cannot_supply_identity(trusted_ingress):
    assert get_client_ip(make_request({"CF-Connecting-IP": "8.8.8.8"},
                                      client=("10.0.0.6", 12345))) == "10.0.0.6"


@pytest.mark.parametrize("cidrs", ["", "0.0.0.0/0", "::/0", "invalid"])
def test_invalid_ingress_configuration_falls_back(trusted_ingress, monkeypatch, cidrs):
    monkeypatch.setenv("TRUSTED_INGRESS_CIDRS", cidrs)
    assert get_client_ip(make_request({"CF-Connecting-IP": "8.8.8.8"})) == "10.0.0.5"


def test_duplicate_cloudflare_headers_rejected(trusted_ingress):
    request = make_request({"CF-Connecting-IP": "8.8.8.8"})
    request.scope["headers"].append((b"cf-connecting-ip", b"1.1.1.1"))
    assert get_client_ip(request) == "10.0.0.5"


@pytest.mark.parametrize("cidrs", ["10.0.0.0/24", "10.0.0.0/8", "2001:db8::/64"])
def test_broad_proxy_network_rejected(trusted_ingress, monkeypatch, cidrs):
    monkeypatch.setenv("TRUSTED_INGRESS_CIDRS", cidrs)
    assert get_client_ip(make_request({"CF-Connecting-IP": "8.8.8.8"})) == "10.0.0.5"


def test_network_policy_separates_verified_and_fallback(trusted_ingress):
    from app.core.rate_limit import (
        get_network_key, registration_network_limit, login_network_limit,
        demo_network_limit, refresh_network_limit,
    )
    verified = get_network_key(make_request({"CF-Connecting-IP": "8.8.8.8"}))
    fallback = get_network_key(make_request())
    assert verified == "verified:8.8.8.8"
    assert fallback == "fallback:10.0.0.5"
    for policy, strict, coarse in [
        (registration_network_limit, "5/hour", "10/hour"),
        (login_network_limit, "20/minute", "40/minute"),
        (demo_network_limit, "10/minute;120/hour", "20/minute;240/hour"),
        (refresh_network_limit, "30/minute", "60/minute"),
    ]:
        assert policy(verified) == strict
        assert policy(fallback) == coarse


def test_verified_clients_on_same_proxy_have_distinct_keys(trusted_ingress):
    from app.core.rate_limit import get_network_key
    assert get_network_key(make_request({"CF-Connecting-IP": "8.8.8.8"})) != get_network_key(
        make_request({"CF-Connecting-IP": "1.1.1.1"}))


def test_throttle_monitor_does_not_log_identity(caplog):
    from app.core.rate_limit import log_auth_throttle
    request = make_request({"CF-Connecting-IP": "8.8.8.8"})
    request.scope["path"] = "/api/v1/auth/login"
    log_auth_throttle(request)
    assert "identity_mode=fallback" in caplog.text
    assert "8.8.8.8" not in caplog.text
    assert "10.0.0.5" not in caplog.text
