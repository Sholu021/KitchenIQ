import pytest
from app.core.auth_settings import validate_auth_settings


@pytest.mark.parametrize("settings", [
    {"RENDER": "true", "COOKIE_SECURE": "false"},
    {"APP_ENV": "production", "COOKIE_SECURE": "false"},
    {"COOKIE_SAMESITE": "none", "COOKIE_SECURE": "false"},
    {"COOKIE_SAMESITE": "invalid"},
    {"TRUST_RENDER_CF_CLIENT_IP": "true", "TRUSTED_INGRESS_CIDRS": "10.0.0.0/8"},
    {"TRUST_RENDER_CF_CLIENT_IP": "true", "TRUSTED_INGRESS_CIDRS": ""},
])
def test_invalid_auth_configuration(monkeypatch, settings):
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(RuntimeError):
        validate_auth_settings()


def test_explicit_ingress_and_secure_cookie(monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("COOKIE_SECURE", "true")
    monkeypatch.setenv("COOKIE_SAMESITE", "none")
    monkeypatch.setenv("TRUST_RENDER_CF_CLIENT_IP", "true")
    monkeypatch.setenv("TRUSTED_INGRESS_CIDRS", "10.0.0.5/32,fd00::1/128")
    validate_auth_settings()
