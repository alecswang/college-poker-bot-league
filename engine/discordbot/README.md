# League Bot (Discord)

Welcome messages, school tags and league info for the College Poker Bot League Discord.
Reads only the league's public JSON on the same server; no admin key, no database access.

Commands: `/leaderboard`, `/team`, `/schools`, `/next`, `/links` (and `/school` until the picker is on).
Posts each night's top 10 in #leaderboard.

School tags: one message in #pick-your-school with school menus plus **Add my school** and **Remove my tag**.
Make #pick-your-school read-only for @everyone (League Bot may send), then turn it on with
`sudo -u league touch /srv/league/data/school_panel_on && sudo systemctl restart league-discord`.
With it on, `/school` goes away and the welcome message points to #pick-your-school. The menus follow
the league's school list (`/api/school-tags`) and any school roles already in the server.

Discord permissions: View Channels, Send Messages, Embed Links, Read Message History, Manage Roles
(Manage Roles only so it can give school tags; the League Bot role must sit above the school roles).
Privileged intent: Server Members (for the welcome message).

Install on the league server, as root:

    bash /srv/league/engine/discordbot/setup.sh
    bash /srv/league/engine/discordbot/set-token.sh      # paste the token at the hidden prompt

Logs: `journalctl -u league-discord -f`. Stop: `systemctl stop league-discord`.
