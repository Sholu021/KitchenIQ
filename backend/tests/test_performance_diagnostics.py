import asyncio
import logging


from app.core.performance_diagnostics import (
    PerformanceDiagnosticsMiddleware,
    _request_metrics,
    record_sql_duration,
)


def test_sql_timing_recorder_accumulates_only_inside_request_context():
    metrics = {
        "sql_stack": [],
        "sql_count": 0,
        "sql_total_ms": 0.0,
        "sql_max_ms": 0.0,
    }
    token = _request_metrics.set(metrics)
    try:
        record_sql_duration.before(None, None, "SELECT 1", None, None, False)
        record_sql_duration.after(None, None, "SELECT 1", None, None, False)
        assert metrics["sql_count"] == 1
        assert metrics["sql_total_ms"] >= 0
        assert metrics["sql_max_ms"] >= 0
        assert metrics["sql_stack"] == []
    finally:
        _request_metrics.reset(token)


def test_diagnostics_middleware_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("ENABLE_PERF_DIAGNOSTICS", raising=False)

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok", "more_body": False})

    middleware = PerformanceDiagnosticsMiddleware(app)
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/api/v1/dashboard/overview",
        "raw_path": b"/api/v1/dashboard/overview",
        "query_string": b"",
        "headers": [],
        "server": ("testserver", 80),
        "client": ("testclient", 123),
    }

    async def run():
        sent = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        await middleware(scope, receive, send)
        return sent

    sent = asyncio.run(run())
    assert any(item["type"] == "http.response.start" for item in sent)


def test_diagnostics_middleware_logs_aggregates_without_query_string(monkeypatch, caplog):
    monkeypatch.setenv("ENABLE_PERF_DIAGNOSTICS", "true")

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok", "more_body": False})

    middleware = PerformanceDiagnosticsMiddleware(app)
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/api/v1/dashboard/overview",
        "raw_path": b"/api/v1/dashboard/overview",
        "query_string": b"secret=value",
        "headers": [],
        "server": ("testserver", 80),
        "client": ("testclient", 123),
    }

    async def run():
        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            pass

        await middleware(scope, receive, send)

    with caplog.at_level(logging.INFO, logger="app.performance_diagnostics"):
        asyncio.run(run())

    assert "Performance diagnostic:" in caplog.text
    assert "sql_count=0" in caplog.text
    assert "secret=value" not in caplog.text
