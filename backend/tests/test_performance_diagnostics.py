import asyncio
import logging

from app.core.performance_diagnostics import (
    PerformanceDiagnosticsMiddleware,
    _request_metrics,
    phase_timer,
    record_sql_duration,
    timed_phase,
)


def _scope(path="/api/v1/dashboard/overview", query_string=b""):
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": query_string,
        "headers": [],
        "server": ("testserver", 80),
        "client": ("testclient", 123),
    }


def test_timed_phase_accumulates_duration_and_preserves_return_value():
    metrics = {"phase_ms": {}}
    token = _request_metrics.set(metrics)
    try:
        @timed_phase("auth")
        def sample(value):
            return value + 1

        assert sample(4) == 5
        assert metrics["phase_ms"]["auth"] >= 0
    finally:
        _request_metrics.reset(token)


def test_phase_timer_accumulates_named_lookup_duration():
    metrics = {"phase_ms": {}}
    token = _request_metrics.set(metrics)
    try:
        with phase_timer("user_lookup"):
            sum(range(10))

        assert metrics["phase_ms"]["user_lookup"] >= 0
    finally:
        _request_metrics.reset(token)


def test_phase_timer_records_duration_when_operation_raises():
    metrics = {"phase_ms": {}}
    token = _request_metrics.set(metrics)
    try:
        try:
            with phase_timer("auth_session_lookup"):
                raise ValueError("expected")
        except ValueError:
            pass
        else:
            raise AssertionError("expected ValueError")

        assert metrics["phase_ms"]["auth_session_lookup"] >= 0
    finally:
        _request_metrics.reset(token)


def test_timed_phase_records_duration_when_function_raises():
    metrics = {"phase_ms": {}}
    token = _request_metrics.set(metrics)
    try:
        @timed_phase("auth")
        def sample():
            raise ValueError("expected")

        try:
            sample()
        except ValueError:
            pass
        else:
            raise AssertionError("expected ValueError")
        assert metrics["phase_ms"]["auth"] >= 0
    finally:
        _request_metrics.reset(token)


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


def test_failed_sql_execution_clears_timer_before_next_query():
    metrics = {
        "sql_stack": [],
        "sql_count": 0,
        "sql_total_ms": 0.0,
        "sql_max_ms": 0.0,
    }
    token = _request_metrics.set(metrics)
    try:
        # A failed cursor execution runs before_cursor_execute, then handle_error
        # instead of after_cursor_execute.
        record_sql_duration.before(None, None, "SELECT broken", None, None, False)
        assert len(metrics["sql_stack"]) == 1
        record_sql_duration.handle_error(None)

        assert metrics["sql_stack"] == []
        assert metrics["sql_count"] == 0
        assert metrics["sql_total_ms"] == 0.0

        # The next successful query must be timed independently.
        record_sql_duration.before(None, None, "SELECT 1", None, None, False)
        record_sql_duration.after(None, None, "SELECT 1", None, None, False)
        assert metrics["sql_stack"] == []
        assert metrics["sql_count"] == 1
        assert metrics["sql_total_ms"] >= 0
    finally:
        _request_metrics.reset(token)


def test_diagnostics_middleware_is_disabled_by_default(monkeypatch, caplog):
    monkeypatch.delenv("ENABLE_PERF_DIAGNOSTICS", raising=False)

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok", "more_body": False})

    middleware = PerformanceDiagnosticsMiddleware(app)

    async def run():
        sent = []

        async def receive():
            return {"type": "http.disconnect"}

        async def send(message):
            sent.append(message)

        await middleware(_scope(), receive, send)
        return sent

    with caplog.at_level(logging.INFO, logger="app.performance_diagnostics"):
        sent = asyncio.run(run())
    assert any(item["type"] == "http.response.start" for item in sent)
    assert "Performance diagnostic:" not in caplog.text


def test_logs_only_after_final_streaming_body_is_sent(monkeypatch, caplog):
    monkeypatch.setenv("ENABLE_PERF_DIAGNOSTICS", "true")
    send_events = []

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"first", "more_body": True})
        send_events.append("before_final_body")
        await send({"type": "http.response.body", "body": b"last", "more_body": False})
        send_events.append("after_final_body")

    middleware = PerformanceDiagnosticsMiddleware(app)

    async def run():
        async def receive():
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                send_events.append("final_send_entered")
                await asyncio.sleep(0.01)
                send_events.append("final_send_returned")

        await middleware(_scope(query_string=b"secret=value"), receive, send)

    with caplog.at_level(logging.INFO, logger="app.performance_diagnostics"):
        asyncio.run(run())

    assert send_events.index("final_send_returned") < send_events.index("after_final_body")
    assert "Performance diagnostic:" in caplog.text
    assert "status=200" in caplog.text
    assert "auth_ms=" in caplog.text
    assert "auth_session_lookup_ms=" in caplog.text
    assert "user_lookup_ms=" in caplog.text
    assert "organization_lookup_ms=" in caplog.text
    assert "expiry_service_ms=" in caplog.text
    assert "secret=value" not in caplog.text


def test_diagnostics_log_exception_as_server_error(monkeypatch, caplog):
    monkeypatch.setenv("ENABLE_PERF_DIAGNOSTICS", "true")

    async def app(scope, receive, send):
        raise RuntimeError("test failure")

    middleware = PerformanceDiagnosticsMiddleware(app)

    async def run():
        async def receive():
            return {"type": "http.disconnect"}

        async def send(message):
            pass

        try:
            await middleware(_scope(), receive, send)
        except RuntimeError:
            pass

    with caplog.at_level(logging.INFO, logger="app.performance_diagnostics"):
        asyncio.run(run())

    assert "status=500" in caplog.text
