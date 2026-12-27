# 生产部署

简体中文 · [English](deploy.md)

## 准备和上传

Stock Manager 必须已在同一台服务器运行，并已准备好更新后的生产 Compose 和 Caddy 文件。把 `pet.example.com` 的 DNS A 记录指向该服务器。服务器需要 Bash 和 Python 3.11 或更新版本。按实际情况替换示例域名、SSH 用户和目录。以下命令假定 Stock Manager 位于 `$HOME/stock_manager`。

从本机 Pet Manager 仓库上传已审核的提交。服务器端使用普通目录即可。

```bash
set -o pipefail
git archive HEAD | ssh deploy@stock.example.com 'mkdir "$HOME/pet-manager" && tar -x -C "$HOME/pet-manager"'
```

在服务器上一次性写入 `$HOME/pet-manager/.env` 的四项部署配置，并将权限设为 600。命令使用 `openssl rand -hex 32` 生成两个数据库密码和两个不同的共用密钥。十六进制密码可以直接嵌入 Compose 的数据库 URL。将同一确认密钥和同一服务密钥分别写入两边对应的环境变量，密钥值不会显示在终端或写进 shell 历史。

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

任何共用密钥变更后都要重新创建 Stock Manager 的 `api` 容器，让它读取新的环境变量。仅 restart 会保留旧配置。Pet Manager 的服务密钥留空时，夜间账号清理关闭。

## 首次部署

在服务器上构建 Pet Manager、启动 MySQL、运行迁移，再启动后端。

```bash
set -e
cd "$HOME/pet-manager"
docker compose -f docker-compose.prod.yml build pet-api
docker compose -f docker-compose.prod.yml up -d --wait pet-mysql
docker compose -f docker-compose.prod.yml run --rm --no-deps pet-api alembic upgrade head
docker compose -f docker-compose.prod.yml up -d --wait --no-deps --no-build pet-api
```

后端健康后，在 Stock Manager 上启用子域名。编辑它现有的生产 `.env`，设置 `PET_MANAGER_DOMAIN=pet.example.com`。重新创建 Caddy 并检查公开 HTTPS。

```bash
cd "$HOME/stock_manager"
docker compose -f docker-compose.prod.yml up -d --force-recreate --no-deps caddy
curl --fail --show-error --retry 10 --retry-all-errors https://pet.example.com/health
```

## 升级和回退

从本机仓库上传下一个已审核的版本到新目录。

```bash
set -o pipefail
git archive HEAD | ssh deploy@stock.example.com 'mkdir "$HOME/pet-manager-next" && tar -x -C "$HOME/pet-manager-next"'
```

在服务器上复制私有环境文件，并在构建前为正在运行的镜像添加标签。记录 Alembic 版本和脚本输出的完整备份路径。旧后端继续运行时构建并备份，在替换文件和运行迁移前停止旧后端。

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

如果未执行新迁移，使用 previous 镜像并保留当前数据库。如果执行了新迁移或迁移执行到一半失败，先停止后端，按下面的步骤恢复升级前备份。**恢复会丢掉备份完成后写入的数据。**

```bash
set -e
cd "$HOME/pet-manager"
docker compose -f docker-compose.prod.yml stop pet-api
docker image tag pet-manager-api:previous pet-manager-api:current
docker compose -f docker-compose.prod.yml up -d --wait --force-recreate --no-deps --no-build pet-api
curl --fail --show-error https://pet.example.com/health
```

## 备份和恢复

以运行 Docker 的用户执行 `crontab -e` 添加任务，按服务器本地时间每天 04:30 执行。脚本默认保留最新 14 份备份。备份和 MySQL 数据卷在同一块硬盘上，请把已完成的备份另存到另一台机器。

```cron
30 4 * * * cd "$HOME/pet-manager" && ./scripts/backup_prod.sh >> "$HOME/pet-manager-backup.log" 2>&1
```

```bash
rsync -a --include='/backup-*/' --include='/backup-*/database.sql.gz' \
  --include='/backup-*/manifest.json' --exclude='*' \
  "$HOME/pet-manager-backups/" backup@backup.example.com:pet-manager-backups/
```

在服务器上输入之前记录的备份目录，把备份复制到私有临时目录，再检查文件大小、摘要和 gzip 完整性。先导入一个新的临时数据库，再检查数据表和 Alembic 版本。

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

如需替换生产数据，继续使用同一个 Bash 会话。以下命令会删除当前数据库并导入已验证的备份。恢复成功前保持后端停止。迁移回退时，导入完成后执行上面的 previous 镜像命令。

```bash
docker compose -f docker-compose.prod.yml stop pet-api
read -r -p 'Type pet_manager to replace the production database: ' confirm
test "$confirm" = pet_manager
mysql_root --execute="DROP DATABASE pet_manager; CREATE DATABASE pet_manager CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
restore_into pet_manager
```

恢复到同一个版本时，启动后端并重新检查 HTTPS。

```bash
docker compose -f docker-compose.prod.yml up -d --wait --no-deps --no-build pet-api
curl --fail --show-error https://pet.example.com/health
```
