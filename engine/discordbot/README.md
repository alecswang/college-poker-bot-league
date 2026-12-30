# League Bot (Discord)

Welcome messages, school tags and league info for the College Poker Bot League Discord.
Reads only the league's public JSON on the same server; no admin key, no database access.

Commands: `/school`, `/leaderboard`, `/team`, `/schools`, `/next`, `/links`. Posts each night's top 10 in #leaderboard.

Discord permissions: View Channels, Send Messages, Embed Links, Read Message History, Manage Roles
(Manage Roles only so it can give school tags; the League Bot role must sit above the school roles).
Privileged intent: Server Members (for the welcome message).

Install on the league server, as root:

    bash /srv/league/engine/discordbot/setup.sh
    bash /srv/league/engine/discordbot/set-token.sh      # paste the token at the hidden prompt

Logs: `journalctl -u league-discord -f`. Stop: `systemctl stop league-discord`.
