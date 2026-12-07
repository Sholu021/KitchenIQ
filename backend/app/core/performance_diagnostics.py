"""Opt-in, low-cardinality request and SQL timing diagnostics.

Enable with ENABLE_PERF_DIAGNOSTICS=true in a non-production environment.
No SQL text, bind parameters, cookies, tokens, or request query strings are logged.
"""
import contextvars
import logging
import os
from time import perf_counter

from starlette.middleware.base import BaseHTTPMiddleware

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


record_sql_duration = _SQLTimingRecorder()


class PerformanceDiagnosticsMiddleware(BaseHTTPMiddleware):
    """Emit one aggregate timing line per request when explicitly enabled."""

    async def dispatch(self, request, call_next):
        enabled = os.getenv("ENABLE_PERF_DIAGNOSTICS", "").strip().lower() == "true"
        if not enabled or request.url.path in {"/", "/health"}:
            return await call_next(request)

        metrics = {
            "sql_stack": [],
            "sql_count": 0,
            "sql_total_ms": 0.0,
            "sql_max_ms": 0.0,
        }
        token = _request_metrics.set(metrics)
        started = perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            duration_ms = (perf_counter() - started) * 1000
            logger.info(
                "Performance diagnostic: method=%s path=%s status=%s "
                "duration_ms=%.1f sql_count=%s sql_total_ms=%.1f sql_max_ms=%.1f",
                request.method,
                request.url.path,
                status_code,
                duration_ms,
                metrics["sql_count"],
                metrics["sql_total_ms"],
                metrics["sql_max_ms"],
            )
            _request_metrics.reset(token)
