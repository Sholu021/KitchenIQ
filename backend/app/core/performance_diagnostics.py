"""Temporary request-level SQL diagnostics for isolated staging profiling.

Only selected dashboard and AI Insights routes are measured. No SQL text,
parameters, user identifiers, or request bodies are logged.
"""
import logging
import os
from contextvars import ContextVar
from time import perf_counter

from sqlalchemy import event

from app.core.database import engine

logger = logging.getLogger(__name__)
_request_metrics: ContextVar[dict | None] = ContextVar("request_sql_metrics", default=None)
_query_started: ContextVar[float | None] = ContextVar("query_started", default=None)
_listeners_registered = False


def diagnostics_enabled() -> bool:
    """Return whether temporary performance diagnostics are explicitly enabled."""
    return os.getenv("ENABLE_PERFORMANCE_DIAGNOSTICS", "").strip().lower() in {
        "1", "true", "yes", "on"
    }


def _ensure_sql_listeners():
    """Install SQL timing hooks only when diagnostics are explicitly enabled."""
    global _listeners_registered
    if _listeners_registered or not diagnostics_enabled():
        return
    event.listen(engine, "before_cursor_execute", _before_cursor_execute)
    event.listen(engine, "after_cursor_execute", _after_cursor_execute)
    _listeners_registered = True

_TARGET_PATHS = {
    "/api/v1/dashboard/overview",
    "/api/v1/dashboard/executive-summary",
    "/api/v1/dashboard/profit-summary",
    # The production dashboard UI calls this route. Keep the older AI insights
    # path too in case another client still uses it.
    "/api/v1/dashboard/ai-insights",
    "/api/v1/ai/insights",
}


def _before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
    if _request_metrics.get() is not None:
        _query_started.set(perf_counter())


def _after_cursor_execute(conn, cursor, statement, parameters, context, executemany):
    metrics = _request_metrics.get()
    started = _query_started.get()
    if metrics is None or started is None:
        return
    metrics["sql_count"] += 1
    metrics["sql_ms"] += (perf_counter() - started) * 1000
    _query_started.set(None)


async def profile_request(request, call_next):
    path = request.url.path
    if not diagnostics_enabled() or path not in _TARGET_PATHS:
        return await call_next(request)

    _ensure_sql_listeners()

    metrics = {"sql_count": 0, "sql_ms": 0.0}
    token = _request_metrics.set(metrics)
    started = perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        return response
    finally:
        total_ms = (perf_counter() - started) * 1000
        sql_ms = metrics["sql_ms"]
        logger.info(
            "PERF_DIAG path=%s status=%s total_ms=%.2f sql_count=%s "
            "sql_ms=%.2f non_sql_ms=%.2f",
            path, status_code, total_ms, metrics["sql_count"], sql_ms,
            max(total_ms - sql_ms, 0.0),
        )
        _request_metrics.reset(token)
