# KitchenIQ External PostgreSQL Backup Runbook

## Status and scope

This runbook defines a manual, repeatable external backup and isolated restore process for KitchenIQ's Neon PostgreSQL production database. It does not enable automation, change production database settings, create paid infrastructure, or replace Neon snapshots.

**Production safety rule:** never restore into the production branch as part of a test. Restore only into a newly created, isolated Neon branch or another disposable PostgreSQL database.

## Current known backup position

- Neon Free plan was observed to have no scheduled snapshot entries.
- The available manual snapshot was created on 2026-12-02. It is not a current daily backup.
- An isolated branch restored from that snapshot and representative SQL checks succeeded. This was a historical restore test, not proof of a current backup or full application recovery.
- Neon history retention was previously observed as 6 hours. Confirm the current plan and retention in the Neon Console before relying on it.

## Backup design

1. Use `pg_dump` with a **direct, non-pooled** PostgreSQL connection. Do not use a hostname containing `-pooler`.
2. Use a dedicated backup credential with read access to every schema and table that must be protected. The application runtime role may not be able to dump provider-managed schemas such as `neon_auth`; test permissions on a disposable database first.
3. Do not use the application's runtime role as a substitute for a properly scoped backup role if it lacks required schema access. Do not put the Neon owner credential in a scheduled job.
4. Produce PostgreSQL custom-format dumps (`-Fc`), encrypt the dump before upload, and store it outside the Neon project/account in private object storage.
5. Keep a documented retention policy, for example 7 daily, 4 weekly, and 3 monthly encrypted copies. Confirm storage costs and access controls before choosing a provider.
6. Record backup time (UTC), source branch, dump size, checksum, PostgreSQL client version, and result. Never log connection strings, passwords, or secret environment variables.

## Manual backup procedure

Run from a trusted workstation or controlled CI runner with a current PostgreSQL client installed. Use a secret manager or a protected password file; do not put credentials in command arguments, source code, shell history, or logs.

Example environment variables (set securely outside the script):

- `BACKUP_DATABASE_URL`: direct Neon connection string for the dedicated backup role.
- `BACKUP_FILE`: destination path for the dump file.

Example:

```bash
set -euo pipefail
umask 077
pg_dump --version
pg_dump --format=custom --no-owner --no-acl \
  --dbname="$BACKUP_DATABASE_URL" \
  --file="$BACKUP_FILE"
pg_restore --list "$BACKUP_FILE" >/dev/null
sha256sum "$BACKUP_FILE" > "$BACKUP_FILE.sha256"
```

Then encrypt the dump and checksum using an approved encryption tool and upload only the encrypted artifacts to private offsite storage. Verify the uploaded object's size and checksum after upload. Keep encryption keys separately from the backup storage, with access limited to designated operators.

The example above creates a local dump and validates its archive catalogue. It does **not** encrypt, upload, schedule, or prove a successful restore.

## Isolated restore drill

1. Create a new, disposable Neon branch or PostgreSQL database. Confirm its name and endpoint before restoring.
2. Obtain a direct connection string for the isolated target. Confirm it is not the production branch.
3. Download and decrypt the selected backup in a restricted workspace; verify its checksum before decryption.
4. Inspect the archive with `pg_restore --list`.
5. Restore into the isolated target:

```bash
pg_restore --verbose --no-owner --no-acl \
  --dbname="$RESTORE_DATABASE_URL" "$BACKUP_FILE"
```

6. Check the Alembic version, expected schemas/tables, representative row counts, and application-level read workflows using a test configuration pointed only at the isolated target.
7. Record start/end timestamps, backup timestamp, restore duration, errors, and verification results.
8. Delete the disposable restore target only after the drill is complete and only with explicit operator approval.

A successful archive listing is not a restore test. A successful SQL restore is not a complete application recovery test. Record each separately.

## Important PostgreSQL and Neon considerations

- `pg_dump` backs up one database. Roles and cluster-level settings are not included. Maintain a separate, secret-free inventory of required roles, grants, extensions, and provider configuration; recreate credentials through the provider rather than storing passwords in the dump.
- Neon-managed schemas and authentication data may require additional permissions or provider-specific recovery procedures. Decide explicitly whether `neon_auth` is in scope and verify that the backup actually includes the required objects.
- Use a PostgreSQL client version compatible with the source server. Check Neon server version and dump/restore client versions during each drill.
- Keep schema migrations in Git/Alembic. Do not treat a dump as a replacement for migration history.
- Do not upload plaintext dumps to public repositories, GitHub artifacts with broad access, or public object-storage buckets.
- Do not run backup or restore commands against production until credentials, target paths, and expected effects have been reviewed.

## Automation acceptance criteria

Automation is a separate change and must not be considered complete until all of these are demonstrated:

- A scheduled job runs at the agreed frequency and reports success/failure.
- The job uses a dedicated least-privilege backup credential and a direct connection.
- Dumps are encrypted before offsite upload.
- Object storage is private, access-controlled, and has lifecycle retention configured.
- Upload integrity is verified.
- Alerts reach a named operator when a run fails or a backup becomes stale.
- At least one recent backup has been restored into an isolated target and passed application-level checks.
- Secrets are stored in the hosting provider's secret manager, never in Git.
- Expected monthly storage, egress, and compute costs are approved before provisioning.

## Backup record template

| Field | Value |
|---|---|
| Backup ID / filename | |
| Source project / branch | |
| Backup timestamp (UTC) | |
| PostgreSQL client version | |
| Dump size | |
| SHA-256 checksum | |
| Encryption and key reference (no key material) | |
| Offsite object reference | |
| Upload verification | |
| Restore target (isolated) | |
| Restore duration | |
| Schema / migration check | |
| Representative data checks | |
| Application smoke test | |
| Operator and outcome | |

## Launch gate

Until an automated, encrypted offsite backup and a recent isolated application-level restore drill are verified, mark production backup/restore as **not fully verified**. Keep the existing Neon snapshot intact unless the owner explicitly approves a replacement or deletion.
