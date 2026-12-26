"""Opt-in fixed-window storage for limits; never creates schema at runtime."""
import hashlib
import hmac
import os
import time
from contextlib import contextmanager

from fastapi import HTTPException
from limits.storage import Storage
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError


class PostgresRateLimitStorage(Storage):
    STORAGE_SCHEME = ["kitcheniq-postgres"]

    @property
    def base_exceptions(self):
        return SQLAlchemyError

    def __init__(self, uri=None, wrap_exceptions=False, **options):
        super().__init__(uri, wrap_exceptions=wrap_exceptions, **options)
        secret = os.environ.get("AUTH_RATE_LIMIT_HMAC_KEY", "").encode()
        url = os.environ.get("AUTH_RATE_LIMIT_DATABASE_URL", "")
        if len(secret) < 32 or not url.startswith(("postgresql://", "postgresql+psycopg2://")):
            raise RuntimeError("Postgres rate limiter requires dedicated URL and HMAC key")
        self.max_keys = int(os.getenv("AUTH_RATE_LIMIT_MAX_KEYS", "10000"))
        if not 1 <= self.max_keys <= 1000000:
            raise RuntimeError("Invalid authentication counter capacity")
        self.secret = secret
        self.engine = create_engine(
            url, pool_size=2, max_overflow=0, pool_timeout=2,
            pool_pre_ping=True, hide_parameters=True,
            connect_args={"connect_timeout": 3,
                          "options": "-c statement_timeout=2000 -c lock_timeout=1000"},
        )

    def _digest(self, key):
        return hmac.new(self.secret, key.encode(), hashlib.sha256).hexdigest()

    @contextmanager
    def _transaction(self):
        try:
            with self.engine.begin() as conn:
                yield conn
        except SQLAlchemyError:
            # No unbounded fallback and no database error details in responses.
            raise HTTPException(503, "Authentication temporarily unavailable") from None

    def incr(self, key, expiry, elastic_expiry=False, amount=1):
        if expiry <= 0 or amount <= 0:
            raise ValueError("Invalid rate-limit increment")
        with self._transaction() as conn:
            digest = self._digest(key)
            active = text("""SELECT 1 FROM auth_rate_limit_counters
                             WHERE key_digest = :key AND expires_at > statement_timestamp()
                             FOR UPDATE""")
            if conn.execute(active, {"key": digest}).scalar() is None:
                # Serialize admission across processes. Existing active counters
                # continue to work even when new keys must be refused.
                conn.execute(text("SELECT pg_advisory_xact_lock(73102951)"))
                if conn.execute(active, {"key": digest}).scalar() is None:
                    size = conn.execute(text("""SELECT count(*) FROM auth_rate_limit_counters
                                                WHERE expires_at > statement_timestamp()""")).scalar_one()
                    if size >= self.max_keys:
                        raise HTTPException(503, "Authentication temporarily unavailable")
            # Fixed windows use the database clock and a single atomic upsert.
            count = conn.execute(text("""
                INSERT INTO auth_rate_limit_counters (key_digest, hits, expires_at)
                VALUES (:key, :amount, statement_timestamp() + :expiry * interval '1 second')
                ON CONFLICT (key_digest) DO UPDATE SET
                    hits = CASE WHEN auth_rate_limit_counters.expires_at <= statement_timestamp()
                                THEN EXCLUDED.hits
                                ELSE LEAST(auth_rate_limit_counters.hits, 2147483647) + EXCLUDED.hits END,
                    expires_at = CASE WHEN auth_rate_limit_counters.expires_at <= statement_timestamp()
                                          OR :elastic
                                      THEN EXCLUDED.expires_at
                                      ELSE auth_rate_limit_counters.expires_at END
                RETURNING hits
            """), {"key": digest, "amount": amount,
                    "expiry": expiry, "elastic": elastic_expiry}).scalar_one()
            # Bounded cleanup; skip locked rows to avoid blocking other counters.
            conn.execute(text("""
                DELETE FROM auth_rate_limit_counters WHERE key_digest IN (
                    SELECT key_digest FROM auth_rate_limit_counters
                    WHERE expires_at <= statement_timestamp()
                    ORDER BY expires_at LIMIT 32 FOR UPDATE SKIP LOCKED
                )
            """))
            return int(count)

    def get(self, key):
        with self._transaction() as conn:
            return int(conn.execute(text("""
                SELECT hits FROM auth_rate_limit_counters
                WHERE key_digest=:key AND expires_at > statement_timestamp()
            """), {"key": self._digest(key)}).scalar() or 0)

    def get_expiry(self, key):
        with self._transaction() as conn:
            result = conn.execute(text("""
                SELECT extract(epoch FROM expires_at) FROM auth_rate_limit_counters
                WHERE key_digest=:key AND expires_at > statement_timestamp()
            """), {"key": self._digest(key)}).scalar()
            return float(result) if result is not None else time.time()

    def check(self):
        try:
            with self._transaction() as conn:
                conn.execute(text("SELECT 1 FROM auth_rate_limit_counters LIMIT 1"))
            return True
        except HTTPException:
            return False

    def clear(self, key):
        with self._transaction() as conn:
            conn.execute(text("DELETE FROM auth_rate_limit_counters WHERE key_digest=:key"),
                         {"key": self._digest(key)})

    def reset(self):
        # Bulk reset is intentionally unavailable on persistent storage.
        raise NotImplementedError("Persistent counters cannot be bulk reset")
