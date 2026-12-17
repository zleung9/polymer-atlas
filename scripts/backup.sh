#!/usr/bin/env bash
# Manual metadata backup only. File archive/objects need their own backup policy.
set -euo pipefail
umask 077
set -o noclobber
app_directory="${ATLAS_APP_DIRECTORY:-$HOME/polymer-atlas-v2/candidate}"
backup_directory="${ATLAS_BACKUP_DIRECTORY:-$HOME/polymer-atlas-v2/backups}"
compose=(docker compose -p "${ATLAS_COMPOSE_PROJECT:-atlas-candidate}" --project-directory "$app_directory")
mkdir -p "$backup_directory"
backup_file="$backup_directory/atlas-$(date -u +%Y%m%dT%H%M%SZ).dump"
"${compose[@]}" exec -T db pg_dump -U atlas -d polymer_atlas -Fc > "$backup_file"
test -s "$backup_file"
"${compose[@]}" exec -T db pg_restore --list < "$backup_file" > /dev/null
printf 'Database backup created and archive listing verified: %s\n' "$backup_file"
