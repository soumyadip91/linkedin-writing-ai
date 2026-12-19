# Backup job image: the PostgreSQL client matching the server's major version, age and the AWS CLI.
# Runs backup.sh as a scheduled job (render.yaml: backup-nightly); restore.sh and restore_drill.sh are included
# for drills run from the same image.
FROM postgres:16-bookworm
RUN apt-get update \
 && apt-get install -y --no-install-recommends age awscli ca-certificates curl \
 && rm -rf /var/lib/apt/lists/*
RUN useradd --system --create-home backup
WORKDIR /opt/backup
COPY --chown=root:root backup.sh restore.sh restore_drill.sh verify.sql ./
USER backup
ENTRYPOINT []
CMD ["/opt/backup/backup.sh"]
