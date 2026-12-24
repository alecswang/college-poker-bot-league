# Going live: server, domain, signup emails

About 30 minutes in one sitting. Steps marked **(you)** need your accounts or payment.

## 1. Server (you)

Create one Ubuntu 24.04 server with **4 vCPU / 8 GB** (DigitalOcean Basic $48/mo or Vultr Regular
$40/mo; both bill by usage, so Dec 26 to Jan 13 is roughly $25-35). Add your SSH key when asked.
Note its public IPv4 address.

Why this size: a night with ~60 teams is about 100 tables. With typical bots that takes 5-10 minutes
on 4 vCPU; even if every bot used its whole time bank it finishes in about 2.5 hours, well before
morning. 2 vCPU / 4 GB ($20-24/mo) also works for a smaller field but has no slack.

## 2. DNS record (you, Porkbun)

Porkbun > Account > Domain Management > pokerbotleague.com > Details > DNS Records (edit) > add:

| Type | Host | Answer |
|---|---|---|
| A | `league` | the server's IPv4 address |

Leave the existing GitHub Pages records alone. This makes `league.pokerbotleague.com` point to the
server while `pokerbotleague.com` stays on GitHub Pages.

## 3. Install (one command)

```bash
ssh root@SERVER_IP
git clone https://github.com/alecswang/college-poker-bot-league /root/league-src
bash /root/league-src/engine/deploy/setup.sh league.pokerbotleague.com
```

It installs Docker, Caddy (automatic HTTPS), a firewall, 4 GB swap, the bot runner image, the web
app and the 2 AM Pacific nightly timer, runs a sandbox self-test, and prints the **admin key**.
Check https://league.pokerbotleague.com loads (HTTPS can take a minute after DNS updates).

Later updates: `cd /root/league-src && git pull && bash engine/deploy/setup.sh league.pokerbotleague.com`
(keeps data, config and the admin key).

## 4. Signup form script (you, Berkeley Google account)

1. Open the signup form in edit mode > ⋮ menu > **Apps Script**.
2. Replace the editor's contents with `deploy/signup-form/Code.gs`. Save.
3. Project Settings (gear) > tick "Show appsscript.json manifest file", then replace that file
   with `deploy/signup-form/appsscript.json`.
4. Project Settings > Script Properties > add `ADMIN_KEY` = the key setup.sh printed.
5. Pick `previewEmail` in the function menu > Run. Approve the permissions (read this form, send
   email as you, connect to the league server, manage its own triggers). You get one sample email.
6. Run `dryRun`, then `setupTriggers`. Test mode is on: the next signup's email goes only to you.
7. When the test email looks right, set `TEST_MODE: false` and save. Within 15 minutes everyone who
   signed up so far gets their token, and new signups get theirs within seconds.

Mail is sent from your Berkeley Gmail (Workspace limit: 1,500 recipients a day). Replies come to you.

## Day-to-day

```bash
ssh root@SERVER_IP
systemctl status league-web league-nightly.timer      # running? next nightly run?
journalctl -u league-nightly -n 50                    # last night's log
sudo -u league /srv/league/venv/bin/python -m league --config /srv/league/config.json leaderboard
sudo -u league /srv/league/venv/bin/python -m league --config /srv/league/config.json token TEAM_ID   # lost token
sudo -u league /srv/league/venv/bin/python -m league --config /srv/league/config.json finals --top 32 --rounds 50
```

After the Jan 10 night: `systemctl disable --now league-nightly.timer`, then run the finals command
on Jan 11, 12 and 13 (or once with more rounds).

Backups: the database is copied to /srv/league/backups before every nightly run (14 days kept).
Fallback if the form script is off: export the form responses as CSV and run `import-signups`,
which writes a `tokens.csv` you can mail-merge.
