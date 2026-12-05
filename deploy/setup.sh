#!/usr/bin/env bash
# Server setup for Ubuntu 22.04 / 24.04. Safe to run again (e.g. after copying a new version).
#
#   sudo bash deploy/setup.sh transcribe.example.org
#
# Installs Python, ffmpeg and Caddy (automatic HTTPS), creates the "c3" service user, installs the Python
# packages, fills in .env (secret key, address, a team password if none is set), and starts two services:
#   c3-web     the upload page (behind Caddy at https://<domain>)
#   c3-worker  runs process.py on each upload
set -euo pipefail

DOMAIN="${1:?Usage: sudo bash deploy/setup.sh <domain, e.g. transcribe.example.org>}"
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_USER=c3
[ "$(id -u)" -eq 0 ] || { echo "Run with sudo (as root)."; exit 1; }
cd "$APP_DIR"

echo "==> System packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -y -q
apt-get install -y -q python3 python3-venv python3-pip ffmpeg curl gnupg debian-keyring debian-archive-keyring \
    apt-transport-https openssl ufw
if ! command -v caddy >/dev/null 2>&1; then
    curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' \
        | gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
    curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list
    apt-get update -y -q
    apt-get install -y -q caddy
fi

echo "==> Service user and Python packages"
id -u "$APP_USER" >/dev/null 2>&1 || useradd --system --home-dir "$APP_DIR" --shell /usr/sbin/nologin "$APP_USER"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt

echo "==> Settings (.env)"
[ -f .env ] || cp .env.example .env
get_env() { grep -E "^$1=" .env | head -n1 | cut -d= -f2- || true; }
set_env() {
    if grep -qE "^$1=" .env; then sed -i "s|^$1=.*|$1=$2|" .env; else echo "$1=$2" >> .env; fi
}
[ -n "$(get_env SECRET_KEY)" ] || set_env SECRET_KEY "$(openssl rand -hex 32)"
set_env BASE_URL "https://$DOMAIN"
NEW_PASSWORD=""
if [ -z "$(get_env APP_PASSWORD)" ]; then
    NEW_PASSWORD="$(openssl rand -base64 18 | tr -d '/+=' | cut -c1-16)"
    set_env APP_PASSWORD "$NEW_PASSWORD"
fi
mkdir -p uploads output logs
chown -R "$APP_USER:$APP_USER" "$APP_DIR"
chmod 600 .env

echo "==> Services"
for unit in c3-web c3-worker; do
    sed "s|@APP_DIR@|$APP_DIR|g; s|@APP_USER@|$APP_USER|g" "deploy/$unit.service" > "/etc/systemd/system/$unit.service"
done
systemctl daemon-reload
systemctl enable -q c3-web c3-worker
systemctl restart c3-web c3-worker

echo "==> HTTPS (Caddy)"
CADDYFILE="/etc/caddy/Caddyfile"
NEW_CADDY="$DOMAIN {
	encode gzip
	reverse_proxy 127.0.0.1:8000
}
"
if [ -f "$CADDYFILE" ] && ! grep -q "reverse_proxy 127.0.0.1:8000" "$CADDYFILE"; then
    cp "$CADDYFILE" "$CADDYFILE.bak-$(date +%Y%m%d%H%M%S)"     # keep the default/old config
fi
printf '%s' "$NEW_CADDY" > "$CADDYFILE"
systemctl reload caddy || systemctl restart caddy

echo "==> Firewall: allow SSH, HTTP, HTTPS only"
ufw allow OpenSSH >/dev/null
ufw allow 80/tcp >/dev/null
ufw allow 443/tcp >/dev/null
ufw --force enable >/dev/null

sleep 2
echo
systemctl --no-pager --lines=0 status c3-web c3-worker | grep -E "●|Active:" || true
echo
echo "Done. Open https://$DOMAIN"
[ -n "$NEW_PASSWORD" ] && echo "Team password (save it now, it's also in $APP_DIR/.env): $NEW_PASSWORD"
for k in DEEPGRAM_API_KEY OPENROUTER_API_KEY ANTHROPIC_API_KEY; do
    [ -n "$(get_env $k)" ] || echo "Missing $k: add it with  sudo nano $APP_DIR/.env  then  sudo systemctl restart c3-worker"
done
