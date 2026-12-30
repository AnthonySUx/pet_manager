# 部署 Pet Manager

[English](deploy.md) · [开发文档](development.zh-CN.md)

先部署账号服务，再部署 Pet Manager 和可选的 Stock Manager。每套 Compose 项目各自拥有 MySQL 存储卷和网络。三套服务同机部署时，为每个应用创建独立的隧道和域名。分机部署时，每套应用可在自己的服务器上用 Caddy 提供 HTTPS。两种拓扑都使用相同的公开 HTTPS 地址和密钥配对规则。

## 准备服务器

1. 安装 Docker Engine、Docker Compose v2 插件、Git、Python 3.9 或以上、OpenSSL 和 curl。运行 `docker compose version` 并确认能访问本机 Docker 服务。
2. 克隆仓库并切换到待部署的版本。在仓库根目录执行下列命令。只允许受信任且有 Docker 权限的运维人员读取仓库工作副本及其 `.env`。
3. 按账号服务的部署文档配置并启动账号服务。启动前启用 Pet Manager 客户端，将通知回调的基础地址设为 `https://pets.example.com`。账号服务会自行追加 `/api/internal/account-changed`。
4. 按下文选择入口并初始化 `.env`。初始化脚本生成 MySQL 密码和邀请签名密钥。保留 `MYSQL_PASSWORD` 生成时的十六进制格式，Compose 会将该值插入数据库 URL。MySQL 只在使用新存储卷首次启动时读取初始化密码。

### 独占服务器时使用 Caddy

将 `pets.example.com` 的公开 DNS 记录指向服务器。在防火墙放行入站 TCP 80 和 443，将这两个端口留给 Caddy。Caddy 自动申请并续期公开 TLS 证书。

```bash
./scripts/init_env.sh --profile caddy --domain pets.example.com
```

Caddy 入口要求设置 `PUBLIC_HOSTNAME`。它转发 `/health` 和 `/api/` 下的请求，内部命名空间只允许 `POST /api/internal/account-changed`，请求体上限为 2 MB。

### 共用服务器时使用 Cloudflare Tunnel

在 Cloudflare 控制台为 Pet Manager 创建远程管理的隧道。为 `pets.example.com` 创建公开应用路由，源服务填 `http://api:8001`。这个服务名只在本隧道所属的 Compose 项目内使用。允许 Cloudflare Tunnel 建立出站 TCP 和 UDP 7844 连接。

```bash
./scripts/init_env.sh --profile tunnel --domain pets.example.com
```

通过私密编辑器或密码管理器将隧道凭据填入 `TUNNEL_TOKEN`。连接器从环境变量读取令牌。此入口不开放主机端口，会转发所有路径，由 API 自身的认证检查保护。生产 Compose 在两种入口下都关闭 OpenAPI、Swagger UI 和 ReDoc。

将 `COMPOSE_PROFILES` 留空时，Compose 可以启动 MySQL 和 API 供本地运维。切换入口时，先在旧 profile 生效时停止并移除旧入口容器，再修改 `COMPOSE_PROFILES`，填写新入口相应的域名或令牌，然后重新启动项目。每次启用一种入口。变更账号服务入口时，按账号服务文档同步更新它的 `TRUSTED_PROXY_IP_HEADER`。

## 配对服务

服务 URL 使用带协议的公开 HTTPS 基础地址，省略 API 路径。初次部署时，每项密钥填一个值。每个 app 分配独立的调用密钥和通知密钥。Stock Manager 导入密钥与这些值及 Pet Manager 的私有 `INVITE_CODE_SECRET` 分开。

| 来源 | 目标 | 值 |
| --- | --- | --- |
| 账号服务 `SERVICE_ID` | Pet Manager 和 Stock Manager 的 `ACCOUNT_SERVICE_ID` | 迁移与恢复时保留这个 UUID |
| 账号服务公开 HTTPS 地址 | Pet Manager 和 Stock Manager 的 `ACCOUNT_SERVICE_URL` | `https://accounts.example.com` |
| 账号服务 `PET_MANAGER_SERVICE_KEYS` | Pet Manager `ACCOUNT_SERVICE_KEY` | Pet Manager 调用密钥 |
| 账号服务 `PET_MANAGER_NOTIFY_KEY` | Pet Manager `ACCOUNT_NOTIFY_KEYS` | Pet Manager 通知密钥 |
| Pet Manager 公开 HTTPS 地址 | 账号服务 `PET_MANAGER_NOTIFY_URL` | `https://pets.example.com` |
| 账号服务 `STOCK_MANAGER_SERVICE_KEYS` | Stock Manager `ACCOUNT_SERVICE_KEY` | Stock Manager 调用密钥 |
| 账号服务 `STOCK_MANAGER_NOTIFY_KEY` | Stock Manager `ACCOUNT_NOTIFY_KEYS` | Stock Manager 通知密钥 |
| Stock Manager 公开 HTTPS 地址 | 账号服务 `STOCK_MANAGER_NOTIFY_URL` | `https://stock.example.com` |
| Stock Manager 公开 HTTPS 地址 | Pet Manager `STOCK_MANAGER_URL` | `https://stock.example.com` |
| Stock Manager `PET_MANAGER_SERVICE_KEYS` | Pet Manager `STOCK_MANAGER_SERVICE_KEY` | Pet Manager 家庭导入密钥 |

同机部署时，用私有交接文件转交所需字段。以下示例的两个工作副本位于同级目录，在 Pet Manager 仓库根目录执行，并按实际布局调整相对路径。

```bash
(
  umask 077
  set -o noclobber
  awk '
    /^PUBLIC_HOSTNAME=/ {
      sub(/^PUBLIC_HOSTNAME=/, "ACCOUNT_SERVICE_URL=https://")
      print
    }
    /^SERVICE_ID=/ {
      sub(/^SERVICE_ID=/, "ACCOUNT_SERVICE_ID=")
      print
    }
    /^PET_MANAGER_SERVICE_KEYS=/ {
      sub(/^PET_MANAGER_SERVICE_KEYS=/, "ACCOUNT_SERVICE_KEY=")
      sub(/,.*/, "")
      print
    }
    /^PET_MANAGER_NOTIFY_KEY=/ {
      sub(/^PET_MANAGER_NOTIFY_KEY=/, "ACCOUNT_NOTIFY_KEYS=")
      print
    }
  ' ../account-service/.env > .env.account-handoff
)
```

分机部署时，在账号服务工作副本中创建同样的交接文件，将输入路径改为 `.env`。确认目标主机密钥后，通过有加密传输的密码管理器或 SSH 文件传输协议（SFTP）传送。例如，目标主机允许 SSH 时可在来源服务器执行 `scp -p .env.account-handoff pets-host.example.com:pet-manager/.env.account-handoff`。保持文件权限为 600。Stock Manager 导入密钥另用独立的私有交接文件传递。轮换期间，如果来源中有两个值，调用密钥或导入密钥只选第一个有效值。

在目标工作副本中把交接文件合并到已初始化的 `.env`。命令用待交接字段替换占位行，临时文件保持私有，替换是原子的，整个过程不会打印变量值。

```bash
(
  umask 077
  tmp=$(mktemp .env.merge.XXXXXXXX)
  trap 'rm -f "$tmp"' EXIT
  awk -F= '
    NR==FNR {
      entries[$1]=$0
      next
    }
    $1 in entries {
      print entries[$1]
      next
    }
    { print }
  ' \
    .env.account-handoff .env > "$tmp" &&
    mv "$tmp" .env &&
    rm -f .env.account-handoff
)
```

确认传输成功后，移除来源处的交接文件。Stock Manager 配置也可用同样的方法，只转交表中对应的字段和公开地址。避免打印 Compose 展开后的配置，其中含有凭据。

没有部署 Stock Manager 时，将 `STOCK_MANAGER_URL` 和 `STOCK_MANAGER_SERVICE_KEY` 同时留空。Pet Manager 仍可登录、创建本地家庭和使用邀请链接。家庭导入和依赖 Stock Manager 成员关系的邀请需要 Stock Manager。

## 启动并检查 HTTPS

```bash
docker compose -f docker-compose.prod.yml config --quiet
docker compose -f docker-compose.prod.yml up -d --wait mysql
docker compose -f docker-compose.prod.yml build api
docker compose -f docker-compose.prod.yml run --rm --no-deps api alembic upgrade head
docker compose -f docker-compose.prod.yml up -d --wait
curl --fail --silent --show-error https://pets.example.com/health
curl --fail --silent --show-error https://pets.example.com/api/health/account-sync
```

首次使用隧道时，Compose 会构建尚未存在的固定版本连接器镜像。启动失败时，可检查 `docker compose -f docker-compose.prod.yml ps` 和选定入口的日志。API 启动后，首次账号同步可能需要一段时间。

从服务器外部监测这两个 HTTPS 路径。相应服务部署后，也用同样方式监测账号服务的 `/health` 和 Stock Manager 的 `/api/health`、`/api/health/account-sync`。容器存活检查只使用 Pet Manager 的 `/health`，账号服务停机时 Pet Manager 可以启动。为账号同步失败单独设置告警。

## 邮件

Pet Manager 由账号服务发送账号邮件。可选用任何支持 SMTP 的邮件服务。在账号服务中配置 `EMAIL_DELIVERY=smtp`、`EMAIL_FROM`、`SMTP_HOST`、`SMTP_PORT`、`SMTP_USER`、`SMTP_PASSWORD` 和 `SMTP_STARTTLS`。按照 SMTP 服务的要求发布发信域的 SPF、DKIM 和 DMARC 记录。测试时用自己的邮箱请求注册验证码，检查收件箱、垃圾邮件和邮件头的认证结果，然后用验证码完成测试注册。

不发邮件时，在账号服务中设置 `EMAIL_DELIVERY=disabled`。注册仍可使用，省略邮箱验证。此时无法通过邮件重置密码、变更邮箱地址或接收账号邮件。已登录用户仍可用当前密码修改密码。

## 备份与恢复

在 Pet Manager 工作副本中运行 `./scripts/backup_prod.sh`。脚本输出已完成的备份目录路径，默认位于 `~/pet-manager-backups`，目标目录中保留最近 14 份已发布备份。可用 `PROD_BACKUP_DIR` 指定其他磁盘上的私有绝对路径，也可用 `--dest` 为本次备份指定位置。通过私有存储或加密传输复制整个 `backup-<时间>-<后缀>` 目录。例如，在目标电脑执行：

```bash
umask 077
mkdir -m 700 -p pet-manager-backup-copy
scp -pr 'pets-host.example.com:pet-manager-backups/backup-<time>-<suffix>' pet-manager-backup-copy/
```

将占位符换成实际目录名，并将 `database.sql.gz` 和 `manifest.json` 保存在同一目录。备份含有私有数据。`.env` 单独存放在密码管理器。保留 `INVITE_CODE_SECRET` 以维持现有邀请链接，并保留账号关联配置以继续访问现有账号。账号服务启动必须提供 `AUTH_SECRET`，它用该值校验未使用的邮件验证码并为未知账号派生预登录盐。现有密码哈希独立于此密钥。也应保留账号服务的 `SERVICE_ID`，它用于关联身份。

原机恢复时，保持 MySQL 运行并使用与备份迁移版本一致的 API 镜像。新机器上先还原保存的 `.env`，启动 MySQL 并构建对应版本的 API 镜像。恢复脚本接受生产备份脚本生成的备份。它先核对清单、gzip、临时 MySQL 数据库的表和迁移版本，再要求输入 `pet_manager`。确认后，脚本停止 API，在 `pre-restore` 子目录中创建保护性备份，然后原子切换数据表。成功后按脚本打印的命令手动启动 API。失败时，检查脚本提示的状态和恢复办法再启动 API。

```bash
./scripts/restore_prod.sh 'pet-manager-backup-copy/backup-<time>-<suffix>'
```

执行时替换为实际备份路径。恢复账号服务时，按其部署文档操作，并在启动其 API 前完成 `after-restore`。

## 升级与回退

在本地获取并切换到发布版本。检查该版本的迁移说明后执行：

```bash
./scripts/upgrade_prod.sh --dry-run
./scripts/upgrade_prod.sh
```

脚本将运行中的镜像标记为 `previous`，构建 `current`，备份 MySQL，停止 API，运行迁移并等待存活检查通过。保存脚本输出的备份路径。备份失败时旧 API 继续运行，迁移失败时 API 保持停止。脚本会按所选项目及实际备份输出回退命令。

迁移失败后手动回退，或回退一次已成功的升级时，先停 API，再恢复上一版镜像标签及对应的升级前备份。按恢复脚本提示手动启动。确认新版本稳定后再清理上一版镜像和配置。

```bash
docker compose -f docker-compose.prod.yml stop api
docker image tag pet-manager-prod:previous pet-manager-prod:current
./scripts/restore_prod.sh "$PRE_UPGRADE_BACKUP"
```

最后一条命令需要先将 `PRE_UPGRADE_BACKUP` 设为脚本输出的路径。数据库会回到该备份的时间点。

## 验证范围

CI 验证两种入口的 Compose 配置并运行 ShellCheck。由于连接 Cloudflare 需要真实隧道令牌，实际隧道路由尚未验证。公开 ACME 证书签发、服务商侧 DNS 和 SMTP 实际收信需要在你的部署中检查。本机 HTTPS 集成验证使用本地信任的 Caddy 证书。
