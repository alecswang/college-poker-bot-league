#!/bin/bash
# Paste into the server's "cloud-init script" box when creating it (Oracle: Show advanced options >
# Management). The server installs the league by itself on first boot; log: /var/log/league-setup.log
apt-get update -q && apt-get install -yq git
git clone https://github.com/alecswang/college-poker-bot-league /root/league-src
bash /root/league-src/engine/deploy/setup.sh league.pokerbotleague.com > /var/log/league-setup.log 2>&1
