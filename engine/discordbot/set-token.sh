#!/usr/bin/env bash
# Saves the League Bot's Discord token on this server only. The token is typed at a hidden prompt,
# never echoed, and stored in /srv/league/discord-bot.env (root only).
set -euo pipefail
ENV=/srv/league/discord-bot.env
read -r -s -p "Paste the bot token from the Discord Developer Portal, then press Enter: " TOKEN; echo
[ -n "$TOKEN" ] || { echo "No token entered, nothing changed."; exit 1; }
umask 077
printf 'DISCORD_TOKEN=%s\n' "$TOKEN" > "$ENV"
chown root:root "$ENV"; chmod 600 "$ENV"
unset TOKEN
systemctl daemon-reload
systemctl enable --now league-discord.service
systemctl restart league-discord.service
sleep 6
if systemctl is-active --quiet league-discord.service; then echo "saved: League Bot is running"; else
  echo "saved, but the bot isn't running. Last log lines:"; journalctl -u league-discord.service -n 15 --no-pager; fi
