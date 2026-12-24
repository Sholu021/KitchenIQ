CREATE TABLE IF NOT EXISTS auth_rate_limit_counters (
    key_digest CHAR(64) PRIMARY KEY,
    hits BIGINT NOT NULL CHECK (hits >= 0),
    expires_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_auth_rate_limit_expiry
    ON auth_rate_limit_counters (expires_at);
