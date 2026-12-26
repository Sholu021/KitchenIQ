# Opt-in PostgreSQL authentication rate limiting

Default: AUTH_RATE_LIMIT_STORAGE=memory. Do not activate on a live service until
the schema, database isolation, TLS, pooler compatibility, quotas, latency and
failure behavior have been separately approved and verified.

For temporary CI PostgreSQL only, tests apply backend/sql/auth_rate_limit.sql.
No automatic runtime DDL is performed. A future reviewed migration must install
the schema before activation. Set AUTH_RATE_LIMIT_STORAGE=postgres,
AUTH_RATE_LIMIT_DATABASE_URL and an independent random AUTH_RATE_LIMIT_HMAC_KEY
(at least 32 bytes). Keep the key stable across instances. Rotation resets
effective buckets. Use a restricted database role.

The adapter uses fixed-window atomic upserts, bounded expired-row cleanup,
small connection pools and explicit 503 on database failure. AUTH_RATE_LIMIT_MAX_KEYS defaults to 10000 active counters per shared table.
Use identical settings on all workers. Admission uses a transaction advisory lock
and a count under PostgreSQL READ COMMITTED isolation. New keys return 503 at capacity.
Measure contention, expiry cleanup and capacity under representative staging load
before activation. Keep the default memory backend on a single worker only. No automatic memory fallback is enabled. Existing peer and account
policies are unchanged. No live database changes are authorized.
