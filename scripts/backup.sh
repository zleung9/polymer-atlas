#!/usr/bin/env bash
# Manual metadata backup only. File archive/objects need their own backup policy.
set -euo pipefail
umask 077
set -o noclobber
app_directory="${ATLAS_APP_DIRECTORY:-/opt/polymer-datahub/app}"
backup_directory="${ATLAS_BACKUP_DIRECTORY:-/opt/polymer-datahub/backups}"
mkdir -p "$backup_directory"
backup_file="$backup_directory/atlas-$(date -u +%Y%m%dT%H%M%SZ).dump"
docker compose --project-directory "$app_directory" exec -T db pg_dump -U atlas -d polymer_atlas -Fc > "$backup_file"
test -s "$backup_file"
docker compose --project-directory "$app_directory" exec -T db pg_restore --list < "$backup_file" > /dev/null
printf 'Database backup created and archive listing verified: %s\n' "$backup_file"
