"""Opt-in, low-cardinality request and SQL timing diagnostics.

Enable with ENABLE_PERF_DIAGNOSTICS=true in a non-production environment.
No SQL text, bind parameters, cookies, tokens, or request query strings are logged.
"""
import contextvars
import logging
import os
from contextlib import contextmanager
from functools import wraps
from time import perf_counter

logger = logging.getLogger("app.performance_diagnostics")
_request_metrics = contextvars.ContextVar("kitcheniq_request_metrics", default=None)


class _SQLTimingRecorder:
    @staticmethod
    def before(conn, cursor, statement, parameters, context, executemany):
        metrics = _request_metrics.get()
        if metrics is not None:
            metrics["sql_stack"].append(perf_counter())

    @staticmethod
    def after(conn, cursor, statement, parameters, context, executemany):
        metrics = _request_metrics.get()
        if metrics is None or not metrics["sql_stack"]:
            return
        elapsed_ms = (perf_counter() - metrics["sql_stack"].pop()) * 1000
        metrics["sql_count"] += 1
        metrics["sql_total_ms"] += elapsed_ms
        metrics["sql_max_ms"] = max(metrics["sql_max_ms"], elapsed_ms)

    @staticmethod
    def handle_error(exception_context):
        metrics = _request_metrics.get()
        if metrics is not None and metrics["sql_stack"]:
            metrics["sql_stack"].pop()


record_sql_duration = _SQLTimingRecorder()


@contextmanager
def phase_timer(name):
    metrics = _request_metrics.get()
    if metrics is None:
        yield
        return
    started = perf_counter()
    try:
        yield
    finally:
        elapsed_ms = (perf_counter() - started) * 1000
        metrics["phase_ms"][name] = metrics["phase_ms"].get(name, 0.0) + elapsed_ms


def timed_phase(name):
    def decorate(func):
        @wraps(func)
        def wrapped(*args, **kwargs):
            with phase_timer(name):
                return func(*args, **kwargs)
        return wrapped
    return decorate


class PerformanceDiagnosticsMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        enabled = os.getenv("ENABLE_PERF_DIAGNOSTICS", "").strip().lower() == "true"
        path = scope.get("path", "")
        if not enabled or path in {"/", "/health"}:
            await self.app(scope, receive, send)
            return

        metrics = {
            "sql_stack": [], "sql_count": 0, "sql_total_ms": 0.0,
            "sql_max_ms": 0.0, "phase_ms": {},
            "pool_wait_ms": 0.0, "pool_hold_ms": 0.0,
            "pool_checkout_count": 0, "pool_timeout_count": 0,
            "pool_checked_out_process_peak": 0, "pool_checked_out_current": 0,
        }
        token = _request_metrics.set(metrics)
        started = perf_counter()
        status_code = 500
        logged = False

        def log_completion():
            nonlocal logged
            if logged:
                return
            logged = True
            duration_ms = (perf_counter() - started) * 1000
            phases = metrics["phase_ms"]
            logger.info(
                "Performance diagnostic: method=%s path=%s status=%s "
                "duration_ms=%.1f sql_count=%s sql_total_ms=%.1f sql_max_ms=%.1f "
                "auth_ms=%.1f auth_session_lookup_ms=%.1f user_lookup_ms=%.1f "
                "organization_lookup_ms=%.1f expiry_service_ms=%.1f "
                "pool_wait_ms=%.1f pool_hold_ms=%.1f pool_checkout_count=%s "
                "pool_timeout_count=%s pool_checked_out_process_peak=%s pool_checked_out_current=%s",
                scope.get("method", "UNKNOWN"), path, status_code, duration_ms,
                metrics["sql_count"], metrics["sql_total_ms"], metrics["sql_max_ms"],
                phases.get("auth", 0.0), phases.get("auth_session_lookup", 0.0),
                phases.get("user_lookup", 0.0), phases.get("organization_lookup", 0.0),
                phases.get("expiry_service", 0.0), metrics["pool_wait_ms"],
                metrics["pool_hold_ms"], metrics["pool_checkout_count"],
                metrics["pool_timeout_count"], metrics["pool_checked_out_process_peak"],
                metrics["pool_checked_out_current"],
            )

        async def send_with_timing(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                log_completion()

        try:
            await self.app(scope, receive, send_with_timing)
        finally:
            log_completion()
            _request_metrics.reset(token)
