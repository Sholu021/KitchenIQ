"""Request-scoped SQLAlchemy connection-pool timing hooks.

The pool.connect wrapper measures acquisition wait (including QueuePool waits).
Pool checkout/checkin events measure connection hold time and observed process concurrency.
"""
from threading import Lock
from time import perf_counter

from sqlalchemy import event
from sqlalchemy.exc import TimeoutError as SQLAlchemyPoolTimeout

from app.core.performance_diagnostics import _request_metrics


class ConnectionPoolDiagnostics:
    def __init__(self, pool):
        self.pool = pool
        self._lock = Lock()
        self._checked_out = 0
        self._peak_checked_out = 0
        self._original_connect = pool.connect

    def install(self):
        def timed_connect(*args, **kwargs):
            metrics = _request_metrics.get()
            if metrics is None:
                return self._original_connect(*args, **kwargs)

            started = perf_counter()
            try:
                connection = self._original_connect(*args, **kwargs)
            except SQLAlchemyPoolTimeout:
                metrics["pool_wait_ms"] += (perf_counter() - started) * 1000
                metrics["pool_timeout_count"] += 1
                raise
            metrics["pool_wait_ms"] += (perf_counter() - started) * 1000
            return connection

        # Engine obtains connections through Pool.connect(); wrapping this public
        # method measures the full acquisition wait, not merely post-checkout time.
        self.pool.connect = timed_connect
        event.listen(self.pool, "checkout", self._on_checkout)
        event.listen(self.pool, "checkin", self._on_checkin)

    def _on_checkout(self, dbapi_connection, connection_record, connection_proxy):
        now = perf_counter()
        metrics = _request_metrics.get()
        # Avoid lock/counter overhead when request diagnostics are disabled.
        if metrics is None:
            return
        with self._lock:
            self._checked_out += 1
            self._peak_checked_out = max(self._peak_checked_out, self._checked_out)
            current = self._checked_out
            peak = self._peak_checked_out

        connection_record.info["_kitcheniq_checkout_started"] = now
        connection_record.info["_kitcheniq_request_metrics"] = metrics
        if metrics is not None:
            metrics["pool_checkout_count"] += 1
            metrics["pool_checked_out_current"] = current
            metrics["pool_checked_out_process_peak"] = max(metrics["pool_checked_out_process_peak"], peak)

    def _on_checkin(self, dbapi_connection, connection_record):
        started = connection_record.info.pop("_kitcheniq_checkout_started", None)
        metrics = connection_record.info.pop("_kitcheniq_request_metrics", None)
        if started is None or metrics is None:
            return

        with self._lock:
            self._checked_out = max(0, self._checked_out - 1)
            current = self._checked_out

        metrics["pool_hold_ms"] += (perf_counter() - started) * 1000
        metrics["pool_checked_out_current"] = current
