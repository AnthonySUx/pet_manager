# Deploy Pet Manager

[简体中文](deploy.zh-CN.md) · [Development](development.md)

Run Account Service first, then Pet Manager and any Stock Manager deployment. Each Compose project owns its MySQL volume and networks. With all three on one host, use a separate tunnel and hostname for each application. With separate hosts, each application can terminate HTTPS with Caddy. Keep the same public HTTPS URLs and key mappings in either layout.

## Prepare the host

1. Install Docker Engine, the Docker Compose v2 plugin, Git, Python 3.9 or newer, OpenSSL and curl. Check `docker compose version` and access to the local Docker daemon.
2. Clone this repository and check out the deployment revision. Run the commands below from its root. Keep the checkout and its `.env` readable only by trusted operators with Docker access.
3. Configure Account Service using its deployment guide. Enable the Pet Manager client there before starting Account Service. Set the callback base to `https://pets.example.com`. Account Service appends `/api/internal/account-changed` itself.
4. Select an ingress and initialize `.env` using one of the next sections. The script creates private MySQL credentials and an invitation signing key. Keep `MYSQL_PASSWORD` in its generated hexadecimal format because Compose inserts it into a database URL. MySQL reads bootstrap passwords on the first start with a new volume.

### Caddy on a dedicated host

Point the public DNS record for `pets.example.com` at the host. Allow inbound TCP 80 and 443 through the firewall and leave both ports free for Caddy. Caddy obtains and renews the public TLS certificate.

```bash
./scripts/init_env.sh --profile caddy --domain pets.example.com
```

The Caddy entrypoint requires `PUBLIC_HOSTNAME`. It forwards `/health` and `/api/` routes. For the internal namespace, it forwards only `POST /api/internal/account-changed`. The request body limit is 2 MB.

### Cloudflare Tunnel on a shared host

In the Cloudflare dashboard, create a remotely managed tunnel for Pet Manager. Create its published application route for `pets.example.com` with origin service `http://api:8001`. Use that name only inside this tunnel's Docker project. Allow outbound Cloudflare Tunnel connections on TCP and UDP 7844.

```bash
./scripts/init_env.sh --profile tunnel --domain pets.example.com
```

Put the tunnel credential in the `TUNNEL_TOKEN` field using a private editor or password manager. The connector reads the token from its environment. This profile publishes no host ports and forwards all paths. API authorization still applies, and the Compose configuration disables OpenAPI, Swagger UI and ReDoc for both ingress options.

With an empty `COMPOSE_PROFILES`, Compose can start MySQL and the API for local operations. For an ingress change, stop and remove the old ingress container while its profile is active, change `COMPOSE_PROFILES` and fill the corresponding hostname or token. Then start the project again. Use one ingress profile at a time. If changing the Account Service ingress, update its `TRUSTED_PROXY_IP_HEADER` at the same time as directed in the Account Service guide.

## Pair the services

Use the public endpoint origin for URL values, with the scheme and no API path. Start with a single value per key. Each app needs distinct caller and notification keys. The Stock Manager import key is separate from those keys and Pet Manager's private `INVITE_CODE_SECRET`.

| Source | Destination | Value |
| --- | --- | --- |
| Account Service `SERVICE_ID` | Pet Manager and Stock Manager `ACCOUNT_SERVICE_ID` | Preserve this UUID across moves and restores |
| Account Service public HTTPS origin | Pet Manager and Stock Manager `ACCOUNT_SERVICE_URL` | `https://accounts.example.com` |
| Account Service `PET_MANAGER_SERVICE_KEYS` | Pet Manager `ACCOUNT_SERVICE_KEY` | Pet Manager caller key |
| Account Service `PET_MANAGER_NOTIFY_KEY` | Pet Manager `ACCOUNT_NOTIFY_KEYS` | Pet Manager notification key |
| Pet Manager public HTTPS origin | Account Service `PET_MANAGER_NOTIFY_URL` | `https://pets.example.com` |
| Account Service `STOCK_MANAGER_SERVICE_KEYS` | Stock Manager `ACCOUNT_SERVICE_KEY` | Stock Manager caller key |
| Account Service `STOCK_MANAGER_NOTIFY_KEY` | Stock Manager `ACCOUNT_NOTIFY_KEYS` | Stock Manager notification key |
| Stock Manager public HTTPS origin | Account Service `STOCK_MANAGER_NOTIFY_URL` | `https://stock.example.com` |
| Stock Manager public HTTPS origin | Pet Manager `STOCK_MANAGER_URL` | `https://stock.example.com` |
| Stock Manager `PET_MANAGER_SERVICE_KEYS` | Pet Manager `STOCK_MANAGER_SERVICE_KEY` | Pet Manager household import key |

On the same host, create a private handoff file with only the required fields. Here the two checkouts are siblings. Run this from the Pet Manager checkout and adapt the relative source directory to your layout.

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

For different hosts, create the same handoff alongside the Account Service checkout, changing the input path to `.env`. Transfer it using an encrypted password manager or SSH File Transfer Protocol (SFTP) after verifying the destination host key. For example, run `scp -p .env.account-handoff pets-host.example.com:pet-manager/.env.account-handoff` from the source host if SSH access is available. Keep its mode at 600. Transfer the selected Stock Manager key in a separate private handoff using the same approach. Copy just the first active caller or import key if the source contains two values during rotation.

In the destination checkout, apply the handoff to the existing `.env`. The selected lines replace the initialized placeholders without printing values. The temporary file is private and the replacement is atomic.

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

Remove any source handoff after confirming the transfer. Use this pattern for the Stock Manager fields as well, selecting only matching variable names and setting the mapped public origins. Avoid printing interpolated Compose configuration, which contains credentials.

If you run without Stock Manager, leave `STOCK_MANAGER_URL` and `STOCK_MANAGER_SERVICE_KEY` both empty. Pet Manager sign-in, local households and invitation links remain available. Household import and invitations based on Stock Manager membership require Stock Manager.

## Start and check HTTPS

```bash
docker compose -f docker-compose.prod.yml config --quiet
docker compose -f docker-compose.prod.yml up -d --wait mysql
docker compose -f docker-compose.prod.yml build api
docker compose -f docker-compose.prod.yml run --rm --no-deps api alembic upgrade head
docker compose -f docker-compose.prod.yml up -d --wait
curl --fail --silent --show-error https://pets.example.com/health
curl --fail --silent --show-error https://pets.example.com/api/health/account-sync
```

For a new tunnel deployment, Compose builds the pinned connector image when it is absent. Examine `docker compose -f docker-compose.prod.yml ps` and the selected ingress logs if startup fails. The first account sync can take time after API startup.

Monitor both HTTPS paths from outside the host. Monitor Account Service `/health` and Stock Manager `/api/health` and `/api/health/account-sync` the same way if applicable. Container liveness checks Pet Manager's `/health`, so an Account Service outage does not prevent Pet Manager from starting. Track sync failures separately.

## Email

Pet Manager relies on Account Service for account email. Any provider offering SMTP can be used. Configure `EMAIL_DELIVERY=smtp`, `EMAIL_FROM`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` and `SMTP_STARTTLS` in Account Service. Publish the sender domain's SPF, DKIM and DMARC records according to the SMTP provider's requirements. To test delivery, request a registration verification code for an address you control and check the inbox, spam folder and authentication results in the received message. Complete test registration with the code.

Set `EMAIL_DELIVERY=disabled` in Account Service for a deployment without email. Registration continues without email verification. Email-based password reset, email address changes and account emails are unavailable. Signed-in users can still change passwords with the current password.

## Back up and restore

Run `./scripts/backup_prod.sh` from the Pet Manager checkout. It prints the finished directory path under `~/pet-manager-backups` and retains the newest 14 published backups in the destination. To put backups on a different disk, set `PROD_BACKUP_DIR` to an absolute private directory, or use `--dest` for a single backup. Copy the entire `backup-<time>-<suffix>` directory using private storage or encrypted transfer. For example, from a destination computer run:

```bash
umask 077
mkdir -m 700 -p pet-manager-backup-copy
scp -pr 'pets-host.example.com:pet-manager-backups/backup-<time>-<suffix>' pet-manager-backup-copy/
```

Replace the placeholder with the exact directory name. Keep `database.sql.gz` and `manifest.json` together. Backups contain private data. Keep `.env` separately in a password manager. Preserve `INVITE_CODE_SECRET` for existing Pet Manager invitation links and the account linkage settings for access to existing accounts. Account Service requires `AUTH_SECRET` at startup and uses it to verify pending email codes and derive prelogin salts for unknown accounts. Existing account password hashes are independent of that secret. Preserve Account Service's `SERVICE_ID` for identity linkage.

To restore on the same host, keep MySQL up and use the API image matching the backup's migration revision. On a fresh host, restore the saved `.env`, start MySQL and build the matching API image before running the restore. The restore accepts dumps generated by these production backup scripts. It checks the manifest, gzip, tables and migration revision in a temporary MySQL database before asking you to type `pet_manager`. After confirmation it stops the API, makes a safety backup under the `pre-restore` subdirectory and switches the tables atomically. It prints the command for manually starting the API after success. If the operation fails, follow its status and recovery message before starting the API.

```bash
./scripts/restore_prod.sh 'pet-manager-backup-copy/backup-<time>-<suffix>'
```

Substitute the actual backup path when running the command. For an Account Service restoration, follow that project's guide and complete its `after-restore` step before starting its API.

## Upgrade and roll back

Fetch and check out the release locally. Review its migration notes and run:

```bash
./scripts/upgrade_prod.sh --dry-run
./scripts/upgrade_prod.sh
```

The script tags the running image as `previous`, builds `current`, backs up MySQL, stops the API, migrates and waits for liveness. Save the printed backup path. A failed backup leaves the old API running. A failed migration leaves the API stopped. Use the printed rollback commands for the selected project and exact backup.

To roll back a successful upgrade, or to recover manually after a migration fails, stop the API, restore the previous image tag and restore its matching pre-upgrade backup. The restore prints the manual start command. Keep the previous release's image and configuration until the new release is stable.

```bash
docker compose -f docker-compose.prod.yml stop api
docker image tag pet-manager-prod:previous pet-manager-prod:current
./scripts/restore_prod.sh "$PRE_UPGRADE_BACKUP"
```

Set `PRE_UPGRADE_BACKUP` to the printed path before running the last command. A database rollback returns the data to that backup's time.

## Verification scope

CI checks the Compose model for both profiles and runs ShellCheck. The connector needs a real token to connect to Cloudflare, so public tunnel routing is unverified. Public ACME certificate issuance, provider-side DNS and SMTP receipt must be checked on your own deployment. Local HTTPS integration uses a locally trusted Caddy certificate.
