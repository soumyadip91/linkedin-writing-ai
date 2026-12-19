#!/usr/bin/env bash
# Restore an encrypted logical backup into a NEW, empty database and verify it.
#
#   restore.sh <backup: s3://.../x.dump.age | /path/x.dump.age> <target database name>
#
# Environment
#   PGHOST PGPORT PGUSER PGPASSWORD  libpq connection with CREATEDB (the target is created here and must not exist)
#   BACKUP_AGE_IDENTITY  path to the age private key file (kept offline / in the secret manager; never in the repo)
#   RESTORE_JOBS         parallel pg_restore jobs (default 4)
#
# It never restores over an existing database: promotion to production is a separate, deliberate step
# (docs/runbooks/restore.md).
set -Eeuo pipefail
s3_args=()
[[ -z "${BACKUP_S3_ENDPOINT_URL:-}" ]] || s3_args=(--endpoint-url "$BACKUP_S3_ENDPOINT_URL")

src="${1:?usage: restore.sh <backup> <target-db>}"
target="${2:?usage: restore.sh <backup> <target-db>}"
: "${BACKUP_AGE_IDENTITY:?BACKUP_AGE_IDENTITY (age private key file) is required}"
[[ "$target" =~ ^[a-z_][a-z0-9_]{0,62}$ ]] || { echo "target database name must match [a-z_][a-z0-9_]*" >&2; exit 2; }
here="$(cd "$(dirname "$0")" && pwd)"

work="$(mktemp -d)"
umask 077
trap 'rm -rf "$work"' EXIT
name="$(basename "$src")"
t0=$(date +%s)

if [[ "$src" == s3://* ]]; then
  aws "${s3_args[@]}" s3 cp --only-show-errors "$src" "$work/$name"
  aws "${s3_args[@]}" s3 cp --only-show-errors "$src.sha256" "$work/$name.sha256"
else
  cp "$src" "$src.sha256" "$work/"
fi
(cd "$work" && sha256sum --check --quiet "$name.sha256")
t_fetch=$(date +%s)

age --decrypt --identity "$BACKUP_AGE_IDENTITY" --output "$work/db.dump" "$work/$name"
rm -f "$work/$name"
t_decrypt=$(date +%s)

# A provider may require the database to be created in its console: an existing database is accepted only if
# it holds no tables.
if [[ -n "$(psql -d postgres -XAtc "SELECT 1 FROM pg_database WHERE datname = '$target'")" ]]; then
  if [[ "$(psql -d "$target" -XAtc "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")" != "0" ]]; then
    echo "database $target already has tables; refusing to restore over it" >&2
    exit 3
  fi
else
  createdb "$target"
fi
# Row-level security is switched on only after the rows, constraints and indexes are in place, so the table owner
# can restore without BYPASSRLS; verify.sql then checks that every tenant table ended up ENABLED and FORCED.
# Extension comments can only be set by the extension's owner, which on a managed database is the provider's
# admin role; they carry no data, so they are skipped. CREATE EXTENSION IF NOT EXISTS stays: it is a no-op where
# the provider's console already enabled the extension.
pg_restore --list "$work/db.dump" | grep -v ' COMMENT - EXTENSION ' > "$work/toc.all"
# Row-level security and its policies are applied last, one at a time. In a parallel run a table can have RLS
# switched on before its policy exists; for that moment it looks empty and a concurrent foreign-key check fails.
grep -E '^[0-9]+; [0-9]+ [0-9]+ (ROW SECURITY|POLICY) ' "$work/toc.all" > "$work/toc.rls" || true
grep -vE '^[0-9]+; [0-9]+ [0-9]+ (ROW SECURITY|POLICY) ' "$work/toc.all" > "$work/toc.list"
# Without superuser or BYPASSRLS, foreign keys on tenant tables are validated through the row-level security
# policy, so the owner restores with the maintenance bypass (rows themselves load before RLS is switched on).
rls_args=()
if [[ "$(psql -d "$target" -XAtc "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user")" != "t" ]]; then
  rls_args=(--enable-row-security)
  export PGOPTIONS="${PGOPTIONS:-} -c app.rls_bypass=on"
fi
# Sections run one after another: in a single parallel run, post-data steps (switching RLS on, validating foreign
# keys) may start before every table's rows are loaded.
for section in pre-data data post-data; do
  pg_restore --exit-on-error --no-owner --no-privileges "${rls_args[@]}" --jobs="${RESTORE_JOBS:-4}" \
    --section="$section" --use-list="$work/toc.list" --dbname="$target" "$work/db.dump"
done
pg_restore --exit-on-error --no-owner --no-privileges "${rls_args[@]}" --use-list="$work/toc.rls" \
  --dbname="$target" "$work/db.dump"
t_restore=$(date +%s)

# Row counts must see every tenant's rows: the owner reads through the policy with the maintenance bypass.
PGOPTIONS="${PGOPTIONS:-} -c app.rls_bypass=on" psql -d "$target" -X -v ON_ERROR_STOP=1 -q -A -F '|' -t \
  -f "$here/verify.sql" > "${RESTORE_REPORT:-/dev/stdout}"
t_verify=$(date +%s)

echo "{\"restored\":\"$name\",\"database\":\"$target\",\"fetch_s\":$((t_fetch - t0)),\"decrypt_s\":$((t_decrypt - t_fetch)),\"restore_s\":$((t_restore - t_decrypt)),\"verify_s\":$((t_verify - t_restore)),\"total_s\":$((t_verify - t0))}"
