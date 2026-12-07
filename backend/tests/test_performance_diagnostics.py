import asyncio
import logging
from types import SimpleNamespace

from sqlalchemy.pool import QueuePool

from app.core.performance_diagnostics import (
    PerformanceDiagnosticsMiddleware, _request_metrics, phase_timer,
    record_sql_duration, timed_phase,
)
from app.core.pool_diagnostics import ConnectionPoolDiagnostics


def _scope(path="/api/v1/dashboard/overview", query_string=b""):
    return {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": "GET", "scheme": "http", "path": path, "raw_path": path.encode(),
        "query_string": query_string, "headers": [],
        "server": ("testserver", 80), "client": ("testclient", 123),
    }


def _metrics():
    return {
        "sql_stack": [], "sql_count": 0, "sql_total_ms": 0.0, "sql_max_ms": 0.0,
        "phase_ms": {}, "pool_wait_ms": 0.0, "pool_hold_ms": 0.0,
        "pool_checkout_count": 0, "pool_timeout_count": 0,
        "pool_checked_out_process_peak": 0, "pool_checked_out_current": 0,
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
    metrics = _metrics()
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
    metrics = _metrics()
    token = _request_metrics.set(metrics)
    try:
        record_sql_duration.before(None, None, "SELECT broken", None, None, False)
        assert len(metrics["sql_stack"]) == 1
        record_sql_duration.handle_error(None)
        assert metrics["sql_stack"] == []
        assert metrics["sql_count"] == 0
        record_sql_duration.before(None, None, "SELECT 1", None, None, False)
        record_sql_duration.after(None, None, "SELECT 1", None, None, False)
        assert metrics["sql_stack"] == []
        assert metrics["sql_count"] == 1
    finally:
        _request_metrics.reset(token)


def test_pool_checkout_checkin_records_hold_time_and_concurrency():
    pool = QueuePool(lambda: object())
    diagnostics = ConnectionPoolDiagnostics(pool)
    metrics = _metrics()
    token = _request_metrics.set(metrics)
    record = SimpleNamespace(info={})
    try:
        diagnostics._on_checkout(None, record, None)
        assert metrics["pool_checkout_count"] == 1
        assert metrics["pool_checked_out_process_peak"] >= 1
        diagnostics._on_checkin(None, record)
        assert metrics["pool_hold_ms"] >= 0
        assert metrics["pool_checked_out_current"] == 0
    finally:
        _request_metrics.reset(token)
        pool.dispose()



def test_pool_events_skip_bookkeeping_without_request_diagnostics():
    pool = QueuePool(lambda: object())
    diagnostics = ConnectionPoolDiagnostics(pool)
    record = SimpleNamespace(info={})
    try:
        diagnostics._on_checkout(None, record, None)
        diagnostics._on_checkin(None, record)
        assert record.info == {}
        assert diagnostics._checked_out == 0
        assert diagnostics._peak_checked_out == 0
    finally:
        pool.dispose()


def test_pool_acquisition_wait_and_timeout_are_recorded():
    from sqlalchemy.exc import TimeoutError as SQLAlchemyPoolTimeout
    pool = QueuePool(lambda: object(), pool_size=1, max_overflow=0, timeout=0.01)
    diagnostics = ConnectionPoolDiagnostics(pool)
    diagnostics.install()
    held_connection = pool.connect()
    metrics = _metrics()
    token = _request_metrics.set(metrics)
    try:
        try:
            pool.connect()
        except SQLAlchemyPoolTimeout:
            pass
        else:
            raise AssertionError("expected pool timeout")
        assert metrics["pool_wait_ms"] >= 0
        assert metrics["pool_timeout_count"] == 1
    finally:
        _request_metrics.reset(token)
        held_connection.close()
        pool.dispose()


def test_diagnostics_middleware_is_disabled_by_default(monkeypatch, caplog):
    monkeypatch.delenv("ENABLE_PERF_DIAGNOSTICS", raising=False)
    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok", "more_body": False})
    middleware = PerformanceDiagnosticsMiddleware(app)
    async def run():
        async def receive():
            return {"type": "http.disconnect"}
        async def send(message):
            pass
        await middleware(_scope(), receive, send)
    with caplog.at_level(logging.INFO, logger="app.performance_diagnostics"):
        asyncio.run(run())
    assert "Performance diagnostic:" not in caplog.text


def test_logs_pool_fields_and_never_logs_query_string(monkeypatch, caplog):
    monkeypatch.setenv("ENABLE_PERF_DIAGNOSTICS", "true")
    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok", "more_body": False})
    middleware = PerformanceDiagnosticsMiddleware(app)
    async def run():
        async def receive():
            return {"type": "http.disconnect"}
        async def send(message):
            pass
        await middleware(_scope(query_string=b"secret=value"), receive, send)
    with caplog.at_level(logging.INFO, logger="app.performance_diagnostics"):
        asyncio.run(run())
    for field in ("pool_wait_ms=", "pool_hold_ms=", "pool_checkout_count=",
                  "pool_timeout_count=", "pool_checked_out_process_peak=",
                  "pool_checked_out_current="):
        assert field in caplog.text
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
