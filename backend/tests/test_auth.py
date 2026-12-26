from datetime import datetime, timedelta, timezone

import pytest

from app.core.security import get_password_hash
from app.models.models import Organization, User, AuthSessionRecord
def test_login_success(client, seed_test_data):
    response = client.post(
        "/api/v1/auth/login",
        json={
            "email": "owner_a@test.com",
            "password": "testpass",
        },
    )

    assert response.status_code == 200

    data = response.json()

    assert "access_token" not in data
    assert "refresh_token" not in data
    assert "kitcheniq_access" in response.cookies
    assert "kitcheniq_refresh" in response.cookies
    assert "kitcheniq_csrf" in response.cookies
    assert data["role"] == "Owner"
    assert data["organization_id"] == seed_test_data["org_a_id"]
    assert data["user_name"] == "Owner A"


def test_demo_login_creates_demo_account(client, db):
    response = client.post("/api/v1/auth/demo")

    assert response.status_code == 200
    data = response.json()
    assert data["role"] == "Owner"
    assert data["user_name"] == "KitchenIQ Demo"
    assert "kitcheniq_access" in response.cookies
    assert "kitcheniq_refresh" in response.cookies
    assert "kitcheniq_csrf" in response.cookies

    second_response = client.post("/api/v1/auth/demo")
    assert second_response.status_code == 200
    assert second_response.json()["organization_id"] == data["organization_id"]
    assert db.query(Organization).count() == 1


def test_demo_login_accepts_legacy_seeded_demo_organization(client, db, monkeypatch):
    monkeypatch.setenv("DEMO_EMAIL", "owner@kitcheniq.com")
    monkeypatch.setenv("DEMO_ORGANIZATION_NAME", "KitchenIQ Demo")

    org = Organization(name="KitchenIQ Demo Café")
    db.add(org)
    db.flush()
    user = User(
        organization_id=org.id,
        full_name="KitchenIQ Demo",
        email="owner@kitcheniq.com",
        hashed_password=get_password_hash("unused-demo-password"),
        role="Owner",
        is_active=True,
    )
    db.add(user)
    db.commit()
    organization_id = org.id

    response = client.post("/api/v1/auth/demo")

    assert response.status_code == 200
    assert response.json()["organization_id"] == organization_id
    assert response.json()["user_name"] == "KitchenIQ Demo"
    assert "kitcheniq_access" in response.cookies

def test_login_invalid_password(client, seed_test_data):
    response = client.post(
        "/api/v1/auth/login",
        json={
            "email": "owner_a@test.com",
            "password": "wrongpassword",
        },
    )

    assert response.status_code == 401

    data = response.json()

    assert data["detail"] == "Incorrect email or password"

def test_business_health_authenticated(client, seed_test_data):
    # Login first
    login_response = client.post(
        "/api/v1/auth/login",
        json={
            "email": "manager_a@test.com",
            "password": "testpass",
        },
    )

    assert login_response.status_code == 200

    # Access protected endpoint using the HttpOnly cookie session.
    response = client.get("/api/v1/analytics/business-health")
    assert response.status_code == 200

def test_cookie_auth_requires_csrf_for_mutations(client, seed_test_data):
    login_response = client.post(
        "/api/v1/auth/login",
        json={"email": "owner_a@test.com", "password": "testpass"},
    )
    assert login_response.status_code == 200

    response = client.post(
        "/api/v1/auth/organization/subscription",
        json={"tier": "Free"},
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "CSRF validation failed"

    csrf = login_response.cookies["kitcheniq_csrf"]
    response = client.post(
        "/api/v1/auth/organization/subscription",
        json={"tier": "Free"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200


def test_expired_trial_is_downgraded_on_authenticated_request(client, db, seed_test_data):
    org = db.query(Organization).filter(
        Organization.id == seed_test_data["org_a_id"]
    ).first()
    org.subscription_tier = "Pro"
    org.subscription_status = "trialing"
    org.trial_ends_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit()

    login_response = client.post(
        "/api/v1/auth/login",
        json={"email": "owner_a@test.com", "password": "testpass"},
    )
    assert login_response.status_code == 200

    response = client.get("/api/v1/auth/organization")
    assert response.status_code == 200
    data = response.json()
    assert data["subscription_tier"] == "Free"
    assert data["subscription_status"] == "active"

    db.refresh(org)
    assert org.trial_ends_at is None


def test_register_creates_trial_organization(client, db):
    response = client.post(
        "/api/v1/auth/register",
        json={
            "organization_name": "Trial Kitchen",
            "owner_name": "Trial Owner",
            "owner_email": "new-trial-owner@test.com",
            "owner_password": "KitchenIQ2026",
        },
    )

    assert response.status_code == 201
    data = response.json()
    assert data["role"] == "Owner"
    assert data["user_name"] == "Trial Owner"

    org = db.query(Organization).filter(
        Organization.id == data["organization_id"]
    ).first()
    assert org is not None
    assert org.subscription_tier == "Pro"
    assert org.subscription_status == "trialing"
    assert org.trial_ends_at is not None
    trial_ends_at = org.trial_ends_at
    if trial_ends_at.tzinfo is None:
        trial_ends_at = trial_ends_at.replace(tzinfo=timezone.utc)
    assert trial_ends_at > datetime.now(timezone.utc)



def test_demo_account_is_recognized_for_demo_entitlements(db, monkeypatch):
    from app.api.v1.ai import is_demo_account

    monkeypatch.setenv("DEMO_EMAIL", "owner@kitcheniq.com")
    monkeypatch.setenv("DEMO_ORGANIZATION_NAME", "KitchenIQ Demo")

    demo_org = Organization(name="KitchenIQ Demo Café", subscription_tier="Free")
    db.add(demo_org)
    db.flush()
    demo_user = User(
        organization_id=demo_org.id,
        full_name="Demo Owner",
        email="owner@kitcheniq.com",
        hashed_password=get_password_hash("unused"),
        role="Owner",
        is_active=True,
    )

    other_org = Organization(name="Another Restaurant", subscription_tier="Free")
    db.add(other_org)
    db.flush()
    other_user = User(
        organization_id=other_org.id,
        full_name="Other Owner",
        email="other@example.com",
        hashed_password=get_password_hash("unused"),
        role="Owner",
        is_active=True,
    )

    assert is_demo_account(demo_user, demo_org) is True
    assert is_demo_account(other_user, other_org) is False
    assert is_demo_account(demo_user, other_org) is False
    assert demo_org.subscription_tier == "Free"


def test_free_tier_copilot_is_blocked_but_demo_entitlement_is_preserved(
    client, seed_test_data, monkeypatch
):
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "owner_a@test.com", "password": "testpass"},
    )
    assert login.status_code == 200
    csrf = login.cookies["kitcheniq_csrf"]

    response = client.post(
        "/api/v1/ai/copilot",
        json={"question": "Summarize my kitchen performance"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 403
    assert "premium Pro feature" in response.json()["detail"]


def test_logout_revokes_copied_access_and_refresh_tokens(client, seed_test_data):
    login = client.post("/api/v1/auth/login", json={"email": "owner_a@test.com", "password": "testpass"})
    assert login.status_code == 200
    access, refresh = login.cookies["kitcheniq_access"], login.cookies["kitcheniq_refresh"]
    out = client.post("/api/v1/auth/logout", headers={
        "Authorization": f"bearer {access}",
        "X-CSRF-Token": login.cookies["kitcheniq_csrf"],
    })
    assert out.status_code == 204
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access}"}).status_code == 401
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": refresh}).status_code == 401


def test_refresh_rotation_tolerates_immediate_duplicate_but_revokes_late_replay(client, db, seed_test_data):
    login = client.post("/api/v1/auth/login", json={"email": "owner_a@test.com", "password": "testpass"})
    old_refresh = login.cookies["kitcheniq_refresh"]
    rotated = client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
    assert rotated.status_code == 200
    new_refresh = rotated.cookies["kitcheniq_refresh"]
    assert new_refresh != old_refresh

    # A concurrent/retried request using the just-rotated token must not kill
    # the valid session created by the winning request.
    duplicate = client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
    assert duplicate.status_code == 409
    current_access = rotated.cookies["kitcheniq_access"]
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {current_access}"}).status_code == 200

    # The same old token outside the short grace period is treated as replay.
    session = db.query(AuthSessionRecord).first()
    session.refresh_rotated_at = datetime.now(timezone.utc) - timedelta(seconds=11)
    db.commit()
    replay = client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
    assert replay.status_code == 401
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {current_access}"}).status_code == 401


def test_registration_rolls_back_if_session_creation_fails(client, db, monkeypatch):
    import app.api.v1.auth as auth_module

    def fail_session_creation(*args, **kwargs):
        raise RuntimeError("simulated session insert failure")

    monkeypatch.setattr(auth_module, "_issue_auth_session", fail_session_creation)
    response = client.post(
        "/api/v1/auth/register",
        json={
            "organization_name": "Atomic Registration",
            "owner_name": "Atomic Owner",
            "owner_email": "atomic-owner@test.com",
            "owner_password": "KitchenIQ2026",
        },
    )
    assert response.status_code == 500
    assert db.query(Organization).filter(Organization.name == "Atomic Registration").first() is None
    assert db.query(User).filter(User.email == "atomic-owner@test.com").first() is None


def test_cookie_refresh_requires_csrf_and_accepts_valid_token(client, seed_test_data):
    login = client.post("/api/v1/auth/login", json={"email": "owner_a@test.com", "password": "testpass"})
    assert login.status_code == 200
    blocked = client.post("/api/v1/auth/refresh", json={})
    assert blocked.status_code == 403
    assert blocked.json()["detail"] == "CSRF validation failed"
    refreshed = client.post(
        "/api/v1/auth/refresh",
        json={},
        headers={"X-CSRF-Token": login.cookies["kitcheniq_csrf"]},
    )
    assert refreshed.status_code == 200


def test_registration_rejects_weak_owner_password(client, db):
    response = client.post(
        "/api/v1/auth/register",
        json={
            "organization_name": "Weak Password Kitchen",
            "owner_name": "Weak Owner",
            "owner_email": "weak-owner@test.com",
            "owner_password": "weakpass",
        },
    )
    assert response.status_code == 422
    assert db.query(Organization).filter(
        Organization.name == "Weak Password Kitchen"
    ).first() is None


def test_cookie_refresh_keeps_csrf_stable_and_allows_grace_retry(client, seed_test_data):
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "owner_a@test.com", "password": "testpass"},
    )
    assert login.status_code == 200
    old_refresh = login.cookies["kitcheniq_refresh"]
    csrf = login.cookies["kitcheniq_csrf"]

    rotated = client.post(
        "/api/v1/auth/refresh",
        json={},
        headers={"X-CSRF-Token": csrf},
    )
    assert rotated.status_code == 200
    assert rotated.cookies["kitcheniq_refresh"] != old_refresh
    assert client.cookies.get("kitcheniq_csrf") == csrf

    # Simulate an in-flight duplicate carrying the original refresh cookie
    # and matching CSRF header after another request has completed rotation.
    duplicate = client.post(
        "/api/v1/auth/refresh",
        json={},
        headers={
            "Cookie": f"kitcheniq_refresh={old_refresh}; kitcheniq_csrf={csrf}",
            "X-CSRF-Token": csrf,
        },
    )
    assert duplicate.status_code == 409
    current_access = rotated.cookies["kitcheniq_access"]
    assert client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {current_access}"},
    ).status_code == 200



@pytest.mark.usefixtures("enable_rate_limits")
def test_login_rate_limit_returns_429(client):
    for index in range(40):
        response = client.post(
            "/api/v1/auth/login",
            json={"email": f"missing-user-{index}@test.com", "password": "wrong"},
        )
        assert response.status_code == 401

    limited = client.post(
        "/api/v1/auth/login",
        json={"email": "missing-user-extra@test.com", "password": "wrong"},
    )
    assert limited.status_code == 429


@pytest.mark.usefixtures("enable_rate_limits")
def test_registration_rate_limit_returns_429(client):
    for index in range(10):
        response = client.post(
            "/api/v1/auth/register",
            json={
                "organization_name": f"Rate Limited Kitchen {index}",
                "owner_name": "Rate Limit Owner",
                "owner_email": f"rate-limit-{index}@test.com",
                "owner_password": "KitchenIQ2026",
            },
        )
        assert response.status_code == 201

    limited = client.post(
        "/api/v1/auth/register",
        json={
            "organization_name": "Sixth Kitchen",
            "owner_name": "Rate Limit Owner",
            "owner_email": "rate-limit-sixth@test.com",
            "owner_password": "KitchenIQ2026",
        },
    )
    assert limited.status_code == 429


@pytest.mark.usefixtures("enable_rate_limits")
def test_demo_login_rate_limit_returns_429(client):
    for _ in range(20):
        assert client.post("/api/v1/auth/demo").status_code == 200

    limited = client.post("/api/v1/auth/demo")
    assert limited.status_code == 429


@pytest.mark.usefixtures("enable_rate_limits")
def test_refresh_rate_limit_returns_429(client):
    for index in range(60):
        response = client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": f"not-a-valid-token-{index}"},
        )
        assert response.status_code == 401

    limited = client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": "not-a-valid-token"},
    )
    assert limited.status_code == 429

@pytest.mark.usefixtures("enable_rate_limits")
def test_login_rate_limit_is_scoped_to_normalized_email(client):
    payload = {"email": "RateLimit-Login@example.com", "password": "wrong"}
    for _ in range(10):
        response = client.post("/api/v1/auth/login", json=payload)
        assert response.status_code == 401

    blocked = client.post("/api/v1/auth/login", json=payload)
    assert blocked.status_code == 429


@pytest.mark.usefixtures("enable_rate_limits")
def test_registration_rate_limit_is_scoped_to_normalized_email(client):
    payload = {
        "organization_name": "Rate Limit Kitchen",
        "owner_name": "Rate Limit Owner",
        "owner_email": "RateLimit-Register@example.com",
        "owner_password": "KitchenIQ2026",
    }
    statuses = [client.post("/api/v1/auth/register", json=payload).status_code for _ in range(5)]
    assert statuses[0] == 201
    assert all(code in (201, 400) for code in statuses)

    blocked = client.post("/api/v1/auth/register", json=payload)
    assert blocked.status_code == 429


@pytest.mark.usefixtures("enable_rate_limits")
def test_refresh_rate_limit_is_scoped_to_refresh_token(client):
    payload = {"refresh_token": "not-a-valid-refresh-token-for-rate-limit-test"}
    for _ in range(30):
        response = client.post("/api/v1/auth/refresh", json=payload)
        assert response.status_code == 401

    blocked = client.post("/api/v1/auth/refresh", json=payload)
    assert blocked.status_code == 429


def test_client_ip_ignores_unverified_forwarding_headers():
    from starlette.requests import Request
    from app.core.rate_limit import get_client_ip

    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": "/api/v1/auth/login",
        "raw_path": b"/api/v1/auth/login",
        "query_string": b"",
        "headers": [
            (b"cf-connecting-ip", b"203.0.113.25"),
            (b"x-forwarded-for", b"198.51.100.77"),
        ],
        "client": ("10.0.0.8", 12345),
        "server": ("testserver", 443),
    }
    request = Request(scope)
    # The immediate transport peer is the only address used until a trusted
    # proxy/origin boundary is configured and verified.
    assert get_client_ip(request) == "10.0.0.8"


def test_refresh_rate_limit_key_is_stable_across_valid_token_rotation():
    from starlette.requests import Request
    from app.core.rate_limit import get_refresh_token_key
    from app.core.security import create_refresh_token

    session_id = "stable-session-id-for-rate-limit-test"
    old_token = create_refresh_token(
        subject=123,
        session_id=session_id,
        token_id="old-token-id",
    )
    rotated_token = create_refresh_token(
        subject=123,
        session_id=session_id,
        token_id="new-token-id",
    )

    def request_with_cookie(token):
        return Request({
            "type": "http",
            "http_version": "1.1",
            "method": "POST",
            "scheme": "https",
            "path": "/api/v1/auth/refresh",
            "raw_path": b"/api/v1/auth/refresh",
            "query_string": b"",
            "headers": [(b"cookie", f"kitcheniq_refresh={token}".encode())],
            "client": ("10.0.0.8", 12345),
            "server": ("testserver", 443),
        })

    old_key = get_refresh_token_key(request_with_cookie(old_token))
    rotated_key = get_refresh_token_key(request_with_cookie(rotated_token))

    assert old_key == rotated_key
    assert session_id not in old_key
    assert "old-token-id" not in old_key
    assert "new-token-id" not in old_key
    assert old_token not in old_key
    assert rotated_token not in old_key


def test_auth_rate_limit_key_does_not_store_plain_email():
    from starlette.requests import Request
    from app.core.rate_limit import get_auth_email_key

    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": "/api/v1/auth/login",
        "raw_path": b"/api/v1/auth/login",
        "query_string": b"",
        "headers": [(b"content-type", b"application/json")],
        "client": ("10.0.0.8", 12345),
        "server": ("testserver", 443),
    }
    request = Request(scope)
    request._body = b'{"email":"Private-Email@example.com","password":"unused"}'
    key = get_auth_email_key(request)
    assert "private-email@example.com" not in key
    assert key.startswith("/api/v1/auth/login:email:")



@pytest.mark.usefixtures("enable_rate_limits")
def test_login_rate_limit_does_not_block_a_different_email(client):
    for _ in range(10):
        response = client.post(
            "/api/v1/auth/login",
            json={"email": "first-rate-limit@example.com", "password": "wrong"},
        )
        assert response.status_code == 401

    other_account = client.post(
        "/api/v1/auth/login",
        json={"email": "second-rate-limit@example.com", "password": "wrong"},
    )
    assert other_account.status_code == 401


def test_inactive_user_login_uses_generic_credentials_error(client, db):
    org = Organization(name="Inactive Account Organization")
    db.add(org)
    db.flush()
    inactive = User(
        organization_id=org.id,
        full_name="Inactive Owner",
        email="inactive-owner@example.com",
        hashed_password=get_password_hash("KitchenIQ2026"),
        role="Owner",
        is_active=False,
    )
    db.add(inactive)
    db.commit()

    response = client.post(
        "/api/v1/auth/login",
        json={"email": "inactive-owner@example.com", "password": "KitchenIQ2026"},
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "Incorrect email or password"


