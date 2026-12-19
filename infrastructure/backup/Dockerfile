# Backup job image: the PostgreSQL client matching the server's major version, age and the AWS CLI.
# Runs backup.sh as a scheduled job (render.yaml: backup-nightly); restore.sh and restore_drill.sh are included
# for drills run from the same image.
FROM postgres:16-bookworm
RUN apt-get update && apt-get upgrade -y --no-install-recommends \
 && apt-get install -y --no-install-recommends age awscli ca-certificates curl \
 && rm -rf /var/lib/apt/lists/* \
 && rm -f /usr/local/bin/gosu  # the server entrypoint's privilege helper; this job never starts a server
# Debian already has a system user named "backup" (uid 34); this job gets its own.
RUN useradd --system --create-home pgbackup
WORKDIR /opt/backup
COPY --chown=root:root backup.sh restore.sh restore_drill.sh verify.sql ./
USER pgbackup
ENTRYPOINT []
CMD ["/opt/backup/backup.sh"]
