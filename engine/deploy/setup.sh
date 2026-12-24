#!/usr/bin/env bash
# One-time setup on a fresh Ubuntu 24.04 server (run as root). Review before running.
set -euo pipefail
APP=/srv/league
apt-get update
apt-get install -y python3-venv python3-pip docker.io caddy git
systemctl enable --now docker

id league >/dev/null 2>&1 || useradd -r -m -d "$APP" -s /usr/sbin/nologin league
usermod -aG docker league
mkdir -p "$APP/data"
cp -r "$(dirname "$0")/.." "$APP/engine"
python3 -m venv "$APP/venv"
"$APP/venv/bin/pip" install -r "$APP/engine/requirements.txt"
[ -f "$APP/config.json" ] || cp "$APP/engine/deploy/config.example.json" "$APP/config.json"
chown -R league:league "$APP"

docker build -f "$APP/engine/deploy/runner.Dockerfile" -t pokerbot-runner:latest "$APP/engine/deploy"

cp "$APP/engine/deploy/league-web.service" "$APP/engine/deploy/league-nightly.service" \
   "$APP/engine/deploy/league-nightly.timer" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now league-web.service league-nightly.timer
echo "Edit /etc/caddy/Caddyfile (see deploy/Caddyfile) for HTTPS, then: systemctl reload caddy"
