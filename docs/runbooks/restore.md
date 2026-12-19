# Runbook: backup and restore

**Targets (NFR-7):** RPO ≤ 15 minutes, RTO ≤ 4 hours, restore drill every quarter.
**Policy:** [DEVELOPMENT.md §4.4](../DEVELOPMENT.md). Redis holds no source-of-truth data and is not backed up.

## 1. What protects the data

| Layer | Recovers from | RPO | Where |
|---|---|---|---|
| Provider point-in-time recovery (PITR) | Bad migration, accidental delete, corruption | Minutes (WAL); this is what meets RPO ≤ 15 min | Render database, retention per plan |
| Nightly logical backup, encrypted | Loss of the provider account or region, PITR window exceeded, moving providers | ≤ 24 h | Separate bucket, separate account, object lock, 35 days |
| Object storage versioning | Overwritten or deleted uploads and exports | 0 | Upload bucket, non-current versions kept 35 days |

The nightly job ([`infrastructure/backup/backup.sh`](../../infrastructure/backup/backup.sh)) runs `pg_dump` in
custom format, checks the archive with `pg_restore --list`, encrypts it with **age** to a public key, and
uploads it with a SHA-256 checksum. The unencrypted dump never leaves the job's scratch disk. The job holds only
the public key, so a compromised job or bucket cannot read earlier backups. A heartbeat URL (dead man's switch)
alerts when a night is missed.

**The decryption key** (`age` identity file) is held by two named people in the password manager and on offline
media. Losing it makes every logical backup unreadable: test that both copies decrypt during each drill.

**Row-level security and backups.** Tenant tables `FORCE ROW LEVEL SECURITY`, which binds even their owner.
Managed providers rarely grant `BYPASSRLS`, so the scripts dump and restore as the table owner through the
policy using the application's maintenance bypass (`app.rls_bypass`). Rows are loaded before RLS is switched
on, RLS and policies are applied last and one at a time, and `verify.sql` fails the restore if any tenant table
does not end up both enabled and forced.

## 2. Restore with PITR (most incidents)

1. Decide the target time: just before the incident (deploy time, first bad request id in the logs).
2. Stop writes: scale `writing-ai-worker-*` and `writing-ai-scheduler` to 0; put `web` in maintenance.
3. Render → database → Recovery → restore to the chosen time **into a new database**. Never overwrite the
   damaged one: it is evidence, and the restore might need repeating.
4. Run the verification against the new database (from a machine or job with the backup image):
   `PGOPTIONS='-c app.rls_bypass=on' psql -d <new> -f infrastructure/backup/verify.sql`.
5. Point `DATABASE_URL` (API, workers, scheduler) at the new database, redeploy, run the checks in
   [deploy.md](deploy.md) §4, then restore workers and scheduler.
6. Record the timings in the log below and write the post-incident review.

## 3. Restore from a logical backup

Use when PITR is not available (provider account lost, outside the window, moving providers).

1. Create an **empty** database (the provider console may have to create it and enable the extensions
   `citext`, `pgcrypto`, `pg_trgm`, `vector`).
2. From the backup image (or any machine with PostgreSQL 16 client tools, `age` and the AWS CLI):

```bash
export PGHOST=... PGUSER=... PGPASSWORD=...                   # owner of the new database
export BACKUP_AGE_IDENTITY=/secure/path/backup-key.txt         # the offline private key
export AWS_ACCESS_KEY_ID=... AWS_SECRET_ACCESS_KEY=...         # read access to the backup bucket
infrastructure/backup/restore.sh s3://<backup-bucket>/postgres/<file>.dump.age <new_database>
```

`restore.sh` checks the SHA-256, decrypts, restores in order (schema, rows, indexes and constraints, then RLS
and policies) and runs `verify.sql`. It refuses a database that already has tables.
3. Then steps 5 and 6 of §2. Data written after the backup's time is lost; tell affected users.

## 4. Quarterly drill

```bash
DRILL_DATABASE=<empty db> infrastructure/backup/restore_drill.sh s3://<backup-bucket>/postgres [<source db>]
```

It restores the newest backup, verifies it, compares per-table row counts and RLS state with the source (exact
only when the source is quiet, for example a PITR clone taken at the backup time), prints timings, and with
`DRILL_DROP=1` drops the drill database. CI runs the same round trip on every push (`operations` job).

Each drill also checks: both holders' copies of the age key decrypt the backup; the heartbeat alert fires when
the job is paused for a night; a PITR restore to a new database works (timed separately).

## 5. Drill log

| Date | Environment | Source size | Backup | Restore + verify | Result | By |
|---|---|---|---|---|---|---|
| 2026-12-18 | Local reference (4 vCPU, 15 GB RAM, local SSD; PostgreSQL 16.16, pgvector 0.8.7), non-superuser owner role | 1.62 GB; 68 tables, 208,574 rows incl. 100,000 passages with 1024-d vectors | 85–87 s; 521 MB encrypted | 84–94 s (3 consecutive runs: 94, 94, 84 s) | Row counts and RLS identical on all 68 tables in every run; tampered file, wrong key and non-empty target refused | Phase 9 |

Extrapolation for the RTO: restore time is dominated by index builds (HNSW) and grows roughly linearly with
passages, so a database ten times larger restores in roughly 15–20 minutes on comparable hardware, well inside
4 hours. **A drill on the real staging database is still required** after the first deployment.
