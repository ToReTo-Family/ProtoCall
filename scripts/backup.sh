#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
backup_dir="$(pwd)/backups/$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$backup_dir"
chmod 700 "$backup_dir"
compose=(docker compose --env-file .env.web)
"${compose[@]}" stop web api scheduler worker-cpu worker-gpu
trap '"${compose[@]}" start api worker-cpu worker-gpu scheduler web' EXIT
"${compose[@]}" exec -T postgres pg_dump -U protocall -d protocall -Fc > "$backup_dir/database.dump"
"${compose[@]}" run --rm --no-deps -T -u root --entrypoint tar api -C /app/data/web -czf - . > "$backup_dir/files.tar.gz"
cp pipeline.yaml "$backup_dir/pipeline.yaml"
(cd "$backup_dir" && sha256sum database.dump files.tar.gz > SHA256SUMS)
echo "Backup: $backup_dir (copy it to a separate host)"
