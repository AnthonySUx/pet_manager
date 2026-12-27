# Production deployment

English · [简体中文](deploy.zh-CN.md)

## Prepare and upload

Stock Manager must already be running on the same server with its updated production Compose and Caddy files. Point the DNS A record for `pet.example.com` at that server. Use Bash and Python 3.11 or newer on the server. Replace the example domains, SSH users and directories as needed. The commands assume Stock Manager is in `$HOME/stock_manager`.

From the local Pet Manager repository, upload the reviewed commit. The server directory can be a plain directory.

```bash
set -o pipefail
git archive HEAD | ssh deploy@stock.example.com 'mkdir "$HOME/pet-manager" && tar -x -C "$HOME/pet-manager"'
```

On the server, create the four production settings in `$HOME/pet-manager/.env` with permissions 600. This is a one-time setup. The command generates the two database passwords and two distinct shared keys with `openssl rand -hex 32`. Hex keeps the application password safe to embed in the Compose database URL. The same confirmation and service keys go into the corresponding variables on both services. Their values stay out of terminal output and shell history.

```bash
(
  set +x
  set -eu
  umask 077
  cd "$HOME/stock_manager"
  test ! -e "$HOME/pet-manager/.env"
  chmod 600 .env
  confirmation=$(openssl rand -hex 32)
  service=$(openssl rand -hex 32)
  test "$confirmation" != "$service"
  root_password=$(openssl rand -hex 32)
  app_password=$(openssl rand -hex 32)
  stock_env=$(mktemp .env.pet.XXXXXX)
  pet_env=$(mktemp "$HOME/pet-manager/.env.pet.XXXXXX")
  trap 'rm -f -- "$stock_env" "$pet_env"' EXIT
  awk '!/^[[:space:]]*(export[[:space:]]+)?PET_MANAGER_(CONFIRMATION|SERVICE)_KEY[[:space:]]*=/' .env > "$stock_env"
  printf '\nPET_MANAGER_CONFIRMATION_KEY=%s\nPET_MANAGER_SERVICE_KEY=%s\n' "$confirmation" "$service" >> "$stock_env"
  printf 'MYSQL_ROOT_PASSWORD=%s\nMYSQL_PASSWORD=%s\nSTOCK_MANAGER_CONFIRMATION_KEY=%s\nSTOCK_MANAGER_SERVICE_KEY=%s\n' \
    "$root_password" "$app_password" "$confirmation" "$service" > "$pet_env"
  mv "$stock_env" .env
  mv "$pet_env" "$HOME/pet-manager/.env"
  docker compose -f docker-compose.prod.yml up -d --wait --force-recreate --no-deps api
)
```

Recreate Stock Manager's `api` after any shared key change so it reads the new environment. A restart keeps the old settings. An empty Pet Manager service key disables nightly account cleanup.

## First deployment

On the server, build Pet Manager, start MySQL, apply migrations, and start the API.

```bash
set -e
cd "$HOME/pet-manager"
docker compose -f docker-compose.prod.yml build pet-api
docker compose -f docker-compose.prod.yml up -d --wait pet-mysql
docker compose -f docker-compose.prod.yml run --rm --no-deps pet-api alembic upgrade head
docker compose -f docker-compose.prod.yml up -d --wait --no-deps --no-build pet-api
```

Once the API is healthy, enable the subdomain on Stock Manager. Edit its existing production `.env` to set `PET_MANAGER_DOMAIN=pet.example.com`. Recreate Caddy and check public HTTPS.

```bash
cd "$HOME/stock_manager"
docker compose -f docker-compose.prod.yml up -d --force-recreate --no-deps caddy
curl --fail --show-error --retry 10 --retry-all-errors https://pet.example.com/health
```

## Upgrade and roll back

From the local repository, upload the next reviewed release to a fresh directory.

```bash
set -o pipefail
git archive HEAD | ssh deploy@stock.example.com 'mkdir "$HOME/pet-manager-next" && tar -x -C "$HOME/pet-manager-next"'
```

On the server, copy the private environment file and tag the running image before building. Record the Alembic revision and the exact backup path printed by the script. Build and back up with the old API running. Stop it before replacing the files or migrating.

```bash
set -e
cd "$HOME/pet-manager-next"
install -m 600 "$HOME/pet-manager/.env" .env
running_api=$(docker compose --project-directory "$HOME/pet-manager" -f "$HOME/pet-manager/docker-compose.prod.yml" ps -q pet-api)
running_image=$(docker inspect --format '{{.Image}}' "$running_api")
docker image tag "$running_image" pet-manager-api:previous
docker compose -f docker-compose.prod.yml build pet-api
cd "$HOME/pet-manager"
docker compose -f docker-compose.prod.yml exec -T pet-api alembic current
./scripts/backup_prod.sh
docker compose -f docker-compose.prod.yml stop pet-api
cd "$HOME"
old_release=$(mktemp -d pet-manager-old.XXXXXX)
mv pet-manager "$old_release/release"
mv pet-manager-next pet-manager
cd pet-manager
docker compose -f docker-compose.prod.yml run --rm --no-deps pet-api alembic upgrade head
docker compose -f docker-compose.prod.yml run --rm --no-deps pet-api alembic current
docker compose -f docker-compose.prod.yml up -d --wait --no-deps --no-build pet-api
curl --fail --show-error https://pet.example.com/health
```

If no new migration ran, use the previous image and keep the database as it is. If a new migration ran or failed partway through, first restore the pre-upgrade backup using the procedure below with the API stopped. **That restore discards writes made after the backup.**

```bash
set -e
cd "$HOME/pet-manager"
docker compose -f docker-compose.prod.yml stop pet-api
docker image tag pet-manager-api:previous pet-manager-api:current
docker compose -f docker-compose.prod.yml up -d --wait --force-recreate --no-deps --no-build pet-api
curl --fail --show-error https://pet.example.com/health
```

## Back up and restore

Add this job with `crontab -e` for the Docker user. It runs at 04:30 server time. The script retains the latest 14 backups by default. Backups and the MySQL volume share a disk. Copy completed backups to another machine.

```cron
30 4 * * * cd "$HOME/pet-manager" && ./scripts/backup_prod.sh >> "$HOME/pet-manager-backup.log" 2>&1
```

```bash
rsync -a --include='/backup-*/' --include='/backup-*/database.sql.gz' \
  --include='/backup-*/manifest.json' --exclude='*' \
  "$HOME/pet-manager-backups/" backup@backup.example.com:pet-manager-backups/
```

On the server, enter the recorded backup directory and copy it into a private temporary directory, and verify its size, digest and gzip stream. Import it into a new temporary database first, then check the tables and Alembic revision.

```bash
set -euo pipefail
cd "$HOME/pet-manager"
read -r -p 'Backup directory: ' backup
umask 077
restore_files=$(mktemp -d)
trap 'rm -rf -- "$restore_files"' EXIT
cp -- "$backup/database.sql.gz" "$backup/manifest.json" "$restore_files/"
backup="$restore_files"
python3 - "$backup" <<'PY'
import hashlib
import json
import sys
from pathlib import Path

directory = Path(sys.argv[1])
dump = directory / "database.sql.gz"
expected = json.loads((directory / "manifest.json").read_text())[dump.name]
with dump.open("rb") as stream:
    digest = hashlib.file_digest(stream, "sha256").hexdigest()
if dump.stat().st_size != expected["size_bytes"] or digest != expected["sha256"]:
    raise SystemExit("Backup does not match its manifest")
PY
gzip -t "$backup/database.sql.gz"
mysql_root() {
  docker compose -f docker-compose.prod.yml exec -T pet-mysql sh -c \
    'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec mysql --user=root "$@"' sh "$@"
}
restore_into() {
  gzip -dc "$backup/database.sql.gz" | mysql_root "$1"
}
check_db="pet_manager_check_$(date -u +%Y%m%d%H%M%S)_$$"
mysql_root --execute="CREATE DATABASE $check_db CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
restore_into "$check_db"
mysql_root "$check_db" --execute="SHOW TABLES; SELECT version_num FROM alembic_version"
mysql_root --execute="DROP DATABASE $check_db"
```

To replace production data, keep using the same Bash session. The following commands delete the current database and import the verified backup. Keep the API stopped until the restore succeeds. For a migration rollback, proceed to the previous-image commands above after import.

```bash
docker compose -f docker-compose.prod.yml stop pet-api
read -r -p 'Type pet_manager to replace the production database: ' confirm
test "$confirm" = pet_manager
mysql_root --execute="DROP DATABASE pet_manager; CREATE DATABASE pet_manager CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
restore_into pet_manager
```

For recovery on the same release, start the API and check HTTPS again.

```bash
docker compose -f docker-compose.prod.yml up -d --wait --no-deps --no-build pet-api
curl --fail --show-error https://pet.example.com/health
```
