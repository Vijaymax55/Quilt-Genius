#!/usr/bin/env bash
# Nightly encrypted backup of the STUDY database, shipped off-box. Run from cron, e.g.
#   15 2 * * *  /srv/quilt/deploy/backup.sh >> /var/log/quilt-backup.log 2>&1
# Needs: docker compose, age (https://age-encryption.org), rclone configured with remote $QUILT_BACKUP_REMOTE.
# The identity store is backed up separately, by whoever holds it; never in this archive.
set -euo pipefail
: "${QUILT_BACKUP_AGE_RECIPIENT:?set to the age public key of the data custodian}"
: "${QUILT_BACKUP_REMOTE:?set to an rclone remote path, e.g. offsite:quilt-backups}"
cd "$(dirname "$0")"
stamp=$(date -u +%Y%m%dT%H%M%SZ)
out="/tmp/quilt-${stamp}.sql.gz.age"
docker compose exec -T db pg_dump -U quilt --no-owner quilt | gzip -9 | age -r "$QUILT_BACKUP_AGE_RECIPIENT" > "$out"
rclone copy "$out" "$QUILT_BACKUP_REMOTE"
rm -f "$out"
echo "$(date -u) backup ${stamp} shipped"
