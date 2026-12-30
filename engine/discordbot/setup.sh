#!/usr/bin/env bash
# Install or update the League Bot. Run as root after the engine is deployed (setup.sh syncs this folder
# to /srv/league/engine/discordbot):   sudo bash /srv/league/engine/discordbot/setup.sh
set -euo pipefail
APP=/srv/league
DIR="$APP/engine/discordbot"
[ -d "$APP/botvenv" ] || python3 -m venv "$APP/botvenv"
"$APP/botvenv/bin/pip" install -q -r "$DIR/requirements.txt"
chown -R league:league "$APP/botvenv"
cp "$DIR/league-discord.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable league-discord.service
if [ -f "$APP/discord-bot.env" ]; then
  systemctl restart league-discord.service
  sleep 5
  systemctl --no-pager --lines=5 status league-discord.service || true
else
  echo "League Bot installed. Next: sudo bash $DIR/set-token.sh"
fi
