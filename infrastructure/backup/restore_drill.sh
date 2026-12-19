#!/usr/bin/env bash
# Quarterly restore drill (NFR-7): restore the newest backup into an isolated database, verify it, compare row
# counts with the source, and print the timings to record in docs/runbooks/restore.md.
#
#   restore_drill.sh <BACKUP_DEST: s3://bucket/prefix | /local/dir> [source database to compare with]
#
# Uses the same environment as restore.sh, plus DRILL_DATABASE (below). The drill database is kept for inspection unless DRILL_DROP=1.
# Row counts can differ from a live source by the writes made since the backup; compare with a quiet source
# (or the PITR clone the backup was taken from) for an exact match.
set -Eeuo pipefail
s3_args=()
[[ -z "${BACKUP_S3_ENDPOINT_URL:-}" ]] || s3_args=(--endpoint-url "$BACKUP_S3_ENDPOINT_URL")
dest="${1:?usage: restore_drill.sh <backup destination> [source-db]}"
source_db="${2:-}"
here="$(cd "$(dirname "$0")" && pwd)"

if [[ "$dest" == s3://* ]]; then
  latest="$(aws "${s3_args[@]}" s3 ls "${dest%/}/" | awk '{print $4}' | grep '\.dump\.age$' | sort | tail -1)"
else
  latest="$(find "$dest" -maxdepth 1 -name '*.dump.age' -printf '%f\n' | sort | tail -1)"
fi
[[ -n "$latest" ]] || { echo "no backups found in $dest" >&2; exit 4; }

# DRILL_DATABASE names an empty database made beforehand, where the provider creates databases and extensions
# only from its console; otherwise restore.sh creates one.
target="${DRILL_DATABASE:-restore_drill_$(date -u +%Y%m%d%H%M%S)}"
report="$(mktemp)"
trap 'rm -f "$report" "$report.src"' EXIT
timings="$(RESTORE_REPORT="$report" "$here/restore.sh" "${dest%/}/$latest" "$target")"
echo "$timings"
grep -v -e '^rows:' -e '^rls:' "$report"

mismatches=0
if [[ -n "$source_db" ]]; then
  PGOPTIONS="${PGOPTIONS:-} -c app.rls_bypass=on" psql -d "$source_db" -X -v ON_ERROR_STOP=1 -q -A -F '|' -t \
    -f "$here/verify.sql" | grep -e '^rows:' -e '^rls:' > "$report.src"
  if diff <(grep -e '^rows:' -e '^rls:' "$report") "$report.src" > /dev/null; then
    echo "row counts and row-level security: identical to $source_db across $(grep -c '^rows:' "$report.src") tables"
  else
    echo "restored database differs from $source_db:" >&2
    diff <(grep -e '^rows:' -e '^rls:' "$report") "$report.src" >&2 || true
    mismatches=1
  fi
fi
echo "total rows restored: $(grep '^rows:' "$report" | awk -F'|' '{s += $2} END {print s}')"

if [[ "${DRILL_DROP:-0}" == "1" ]]; then
  dropdb "$target"
  echo "dropped $target"
fi
exit "$mismatches"
