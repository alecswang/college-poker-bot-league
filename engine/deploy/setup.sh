#!/usr/bin/env bash
# One-time setup on a fresh Ubuntu 24.04 server. Run as root:
#   git clone https://github.com/alecswang/college-poker-bot-league /root/league-src
#   bash /root/league-src/engine/deploy/setup.sh league.pokerbotleague.com
# Safe to run again after a git pull (it keeps the data, config and admin key).
set -euo pipefail
DOMAIN="${1:?usage: setup.sh DOMAIN   (e.g. league.pokerbotleague.com)}"
SRC="$(cd "$(dirname "$0")/.." && pwd)"
APP=/srv/league

echo "== packages"
apt-get update -q
DEBIAN_FRONTEND=noninteractive apt-get install -yq python3-venv python3-pip docker.io caddy ufw sqlite3 rsync
systemctl enable --now docker

echo "== swap (cushion if a few bots use a lot of memory at once)"
if ! swapon --show | grep -q /swapfile; then
  fallocate -l 4G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

echo "== firewall: ssh, http, https only"
ufw allow OpenSSH && ufw allow 80/tcp && ufw allow 443/tcp && ufw --force enable

echo "== app user and code"
id league >/dev/null 2>&1 || useradd -r -m -d "$APP" -s /usr/sbin/nologin league
usermod -aG docker league
mkdir -p "$APP/data" "$APP/backups"
rsync -a --delete --exclude data "$SRC/" "$APP/engine/"
python3 -m venv "$APP/venv"
"$APP/venv/bin/pip" install -q -r "$APP/engine/requirements.txt"

if [ ! -f "$APP/config.json" ]; then
  KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
  python3 - "$APP/engine/deploy/config.example.json" "$APP/config.json" "$KEY" <<'PY'
import json, sys
cfg = json.load(open(sys.argv[1]))
cfg["admin_token"] = sys.argv[3]
json.dump(cfg, open(sys.argv[2], "w"), indent=2)
PY
  chmod 600 "$APP/config.json"
fi
chown -R league:league "$APP"

echo "== bot runner image (Python 3.12 + numpy + pokerkit)"
docker build -q -f "$APP/engine/deploy/runner.Dockerfile" -t pokerbot-runner:latest "$APP/engine/deploy"

echo "== services"
cp "$APP/engine/deploy/league-web.service" "$APP/engine/deploy/league-nightly.service" \
   "$APP/engine/deploy/league-nightly.timer" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now league-web.service league-nightly.timer
systemctl restart league-web.service

echo "== HTTPS for $DOMAIN"
sed "s/league.example.org/$DOMAIN/" "$APP/engine/deploy/Caddyfile" > /etc/caddy/Caddyfile
systemctl reload caddy || systemctl restart caddy

echo "== self-test: 2 bots in the docker sandbox"
sudo -u league -H env LEAGUE_CONFIG="$APP/config.json" "$APP/venv/bin/python" -m league --config "$APP/config.json" \
  play "$APP/engine/sdk/starter_bot" house:call --deals 5 --seed 1 >/dev/null && echo "sandbox OK"
sleep 2
curl -fsS "http://127.0.0.1:8080/healthz" && echo " web OK"

echo
echo "Done. Admin key for the signup form script (keep it private):"
python3 -c "import json; print(json.load(open('$APP/config.json'))['admin_token'])"
echo "Site: https://$DOMAIN  (works once the DNS A record points here)"
