import asyncio
from types import SimpleNamespace

from app.core.performance_diagnostics import profile_request


def _request(path: str):
    return SimpleNamespace(url=SimpleNamespace(path=path))


def test_dashboard_ai_insights_route_emits_performance_diagnostics(
    caplog, monkeypatch
):
    monkeypatch.setenv("ENABLE_PERFORMANCE_DIAGNOSTICS", "true")
    async def call_next(_request):
        return SimpleNamespace(status_code=200)

    with caplog.at_level("INFO", logger="app.core.performance_diagnostics"):
        response = asyncio.run(
            profile_request(
                _request("/api/v1/dashboard/ai-insights"),
                call_next,
            )
        )

    assert response.status_code == 200
    assert (
        "PERF_DIAG path=/api/v1/dashboard/ai-insights status=200"
        in caplog.text
    )


def test_unselected_route_does_not_emit_performance_diagnostics(
    caplog, monkeypatch
):
    monkeypatch.setenv("ENABLE_PERFORMANCE_DIAGNOSTICS", "true")
    async def call_next(_request):
        return SimpleNamespace(status_code=200)

    with caplog.at_level("INFO", logger="app.core.performance_diagnostics"):
        response = asyncio.run(
            profile_request(
                _request("/api/v1/inventory/products"),
                call_next,
            )
        )

    assert response.status_code == 200
    assert "PERF_DIAG" not in caplog.text



def test_ai_timing_logs_require_explicit_opt_in(caplog, monkeypatch):
    from app.services.ai_service import _log_ai_performance

    monkeypatch.delenv("ENABLE_PERFORMANCE_DIAGNOSTICS", raising=False)
    with caplog.at_level("INFO", logger="app.services.ai_service"):
        _log_ai_performance("PERF_DIAG ai_insights provider_ms=%.2f", 12.5)
    assert "PERF_DIAG ai_insights" not in caplog.text

    monkeypatch.setenv("ENABLE_PERFORMANCE_DIAGNOSTICS", "true")
    with caplog.at_level("INFO", logger="app.services.ai_service"):
        _log_ai_performance("PERF_DIAG ai_insights provider_ms=%.2f", 12.5)
    assert "PERF_DIAG ai_insights provider_ms=12.50" in caplog.text

def test_diagnostics_middleware_requires_explicit_opt_in(
    caplog, monkeypatch
):
    monkeypatch.delenv("ENABLE_PERFORMANCE_DIAGNOSTICS", raising=False)
    called = False

    async def call_next(_request):
        nonlocal called
        called = True
        return SimpleNamespace(status_code=200)

    with caplog.at_level("INFO", logger="app.core.performance_diagnostics"):
        response = asyncio.run(
            profile_request(
                _request("/api/v1/dashboard/overview"),
                call_next,
            )
        )

    assert response.status_code == 200
    assert called
    assert "PERF_DIAG" not in caplog.text
