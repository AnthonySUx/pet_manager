#!/usr/bin/env bash
set +x
set -euo pipefail
umask 077

usage() {
    printf 'Usage: %s [--profile caddy|tunnel|none] [--domain hostname]\n' "${0##*/}" >&2
    exit 1
}

ingress=none
domain=
while (( $# )); do
    case "$1" in
        --profile)
            (( $# >= 2 )) || usage
            ingress=$2
            shift 2
            ;;
        --domain)
            (( $# >= 2 )) || usage
            domain=$2
            shift 2
            ;;
        *) usage ;;
    esac
done
case "$ingress" in
    caddy|tunnel)
        if [[ -z "$domain" ]]; then
            printf 'The %s profile requires --domain hostname.\n' "$ingress" >&2
            exit 1
        fi
        ;;
    none) ingress= ;;
    *) usage ;;
esac
if [[ -n "$domain" && ! "$domain" =~ ^([[:alnum:]]([[:alnum:]-]*[[:alnum:]])?\.)+[[:alpha:]][[:alnum:]-]*$ ]]; then
    printf 'Use a DNS hostname without a scheme, port, or path.\n' >&2
    exit 1
fi

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
if [[ -e .env || -L .env ]]; then
    printf '.env already exists. Refusing to overwrite it.\n' >&2
    exit 1
fi
temporary=$(mktemp .env.XXXXXXXX)
trap 'rm -f -- "$temporary"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP
mysql_root_password=$(openssl rand -hex 32)
mysql_password=$(openssl rand -hex 32)
invite_secret=$(openssl rand -hex 32)

cat > "$temporary" <<VALUES
COMPOSE_PROFILES=$ingress
PUBLIC_HOSTNAME=$domain
TUNNEL_TOKEN=
MYSQL_ROOT_PASSWORD=$mysql_root_password
MYSQL_PASSWORD=$mysql_password
ACCOUNT_SERVICE_URL=
ACCOUNT_SERVICE_ID=
ACCOUNT_SERVICE_KEY=
ACCOUNT_NOTIFY_KEYS=
INVITE_CODE_SECRET=$invite_secret
STOCK_MANAGER_URL=
STOCK_MANAGER_SERVICE_KEY=
VALUES

# Publish without replacing a file, symlink or directory created after the initial check.
python3 - "$temporary" <<'PY'
import os
import sys

try:
    os.link(sys.argv[1], ".env")
except OSError:
    sys.exit("Could not publish .env. An existing path was preserved.")
PY
printf 'Created .env with mode 600. Set these variables before starting:\n'
printf '  %s\n' ACCOUNT_SERVICE_URL ACCOUNT_SERVICE_ID ACCOUNT_SERVICE_KEY ACCOUNT_NOTIFY_KEYS
if [[ "$ingress" == tunnel ]]; then
    printf '  %s\n' TUNNEL_TOKEN
fi
printf 'Optional Stock Manager integration variables:\n'
printf '  %s\n' STOCK_MANAGER_URL STOCK_MANAGER_SERVICE_KEY
