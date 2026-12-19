#!/usr/bin/env bash
# Logical backup of the application database: pg_dump (custom format) -> integrity check -> age encryption
# -> object storage, with a SHA-256 checksum beside it. Runs nightly and before every production migration.
#
# This is the provider-independent copy. Point-in-time recovery (RPO <= 15 min) comes from the managed
# PostgreSQL provider's PITR; see docs/runbooks/restore.md.
#
# Environment
#   PGHOST PGPORT PGUSER PGPASSWORD PGDATABASE  libpq connection (read-only role is enough)
#   BACKUP_AGE_RECIPIENT  age public key (age1...). The private key is NOT given to this job: a compromised
#                         backup job cannot read earlier backups.
#   BACKUP_DEST           s3://bucket/prefix (AWS S3, or any S3 API such as Cloudflare R2 with BACKUP_S3_ENDPOINT_URL;
#                         credentials from AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY, write-only to that prefix)
#                         or an absolute local directory (drills and development)
#   BACKUP_LABEL          optional, e.g. "nightly" or "pre-deploy-<sha>" (default nightly)
#   BACKUP_HEARTBEAT_URL  optional dead man's switch (healthchecks.io style): pinged on success, <url>/fail on
#                         failure, so a job that silently stops running also raises an alert.
#   BACKUP_WORKDIR        optional scratch directory (default: mktemp); needs room for one compressed dump
set -Eeuo pipefail
s3_args=()
[[ -z "${BACKUP_S3_ENDPOINT_URL:-}" ]] || s3_args=(--endpoint-url "$BACKUP_S3_ENDPOINT_URL")

: "${PGDATABASE:?PGDATABASE is required}"
: "${BACKUP_AGE_RECIPIENT:?BACKUP_AGE_RECIPIENT (age public key) is required}"
: "${BACKUP_DEST:?BACKUP_DEST (s3://... or a local directory) is required}"
label="${BACKUP_LABEL:-nightly}"
[[ "$label" =~ ^[A-Za-z0-9._-]+$ ]] || { echo "BACKUP_LABEL may contain only letters, digits, . _ -" >&2; exit 2; }

heartbeat() {
  [[ -n "${BACKUP_HEARTBEAT_URL:-}" ]] || return 0
  curl -fsS -m 10 --retry 3 -o /dev/null "${BACKUP_HEARTBEAT_URL}$1" || echo "warning: heartbeat ping failed" >&2
}
on_error() {
  local status=$?
  echo "backup FAILED (exit $status)" >&2
  heartbeat /fail
  exit "$status"
}
trap on_error ERR

workdir="${BACKUP_WORKDIR:-$(mktemp -d)}"
umask 077
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
name="${PGDATABASE}-${stamp}-${label}.dump.age"
plain="$workdir/${PGDATABASE}-${stamp}.dump"
started=$(date +%s)

# --no-owner/--no-privileges: restorable into a fresh managed database whose role names differ.
# Row-level security policies, FORCE flags, indexes and extensions are part of the schema and are kept.
#
# Tenant tables FORCE row-level security, which applies even to their owner. A superuser or BYPASSRLS role
# dumps them directly. Managed providers rarely grant either, so the table owner instead dumps through the
# policy, using the application's own maintenance bypass (app.rls_bypass), and the dump says so.
rls_args=()
if [[ "$(psql -XAtc "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user")" != "t" ]]; then
  rls_args=(--enable-row-security)
  export PGOPTIONS="${PGOPTIONS:-} -c app.rls_bypass=on"
fi
pg_dump --format=custom --compress=6 --no-owner --no-privileges "${rls_args[@]}" --file="$plain"
pg_restore --list "$plain" > /dev/null  # the archive is readable and complete before it leaves this machine

age --encrypt --recipient "$BACKUP_AGE_RECIPIENT" --output "$workdir/$name" "$plain"
rm -f "$plain"  # never store or upload the unencrypted dump
(cd "$workdir" && sha256sum "$name" > "$name.sha256")

if [[ "$BACKUP_DEST" == s3://* ]]; then
  aws "${s3_args[@]}" s3 cp --only-show-errors "$workdir/$name" "${BACKUP_DEST%/}/$name"
  aws "${s3_args[@]}" s3 cp --only-show-errors "$workdir/$name.sha256" "${BACKUP_DEST%/}/$name.sha256"
else
  mkdir -p "$BACKUP_DEST"
  cp "$workdir/$name" "$workdir/$name.sha256" "$BACKUP_DEST/"
fi
size=$(stat -c %s "$workdir/$name")
rm -f "$workdir/$name" "$workdir/$name.sha256"
[[ -n "${BACKUP_WORKDIR:-}" ]] || rmdir "$workdir"

echo "{\"backup\":\"$name\",\"bytes\":$size,\"seconds\":$(( $(date +%s) - started ))}"
heartbeat ""
