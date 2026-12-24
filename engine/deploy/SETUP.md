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

## 4. Signup and token emails

Teams sign up at https://league.pokerbotleague.com/register: same questions as the Google Form,
team names must be unique (checked as they type), and the token shows on screen right away.

To also email the token, the server needs an SMTP sender. Recommended: a free Resend account
(3,000 emails a month, 100 a day) sending from `league@pokerbotleague.com`:
1. Sign up at resend.com, add the domain `pokerbotleague.com`, and add the DNS records it shows on Porkbun.
2. Create an API key, then on the server put it in `/srv/league/config.json`:
   `"mail": {"host": "smtp.resend.com", "port": 465, "username": "resend", "password": "<API key>", "reply_to": "<your email>"}`
3. `systemctl restart league-web`, then send yourself a sample:
   `sudo -u league /srv/league/venv/bin/python -m league --config /srv/league/config.json test-email you@example.com`

(A personal Gmail with an app password also works: host `smtp.gmail.com`, port 465, your address and
the app password. Berkeley accounts sign in through CalNet, so they can't be used this way.)

Move the Google Form signups over once mail works: File > Download responses (.csv) from the form, copy
it to the server, then
`sudo -u league /srv/league/venv/bin/python -m league --config /srv/league/config.json import-signups responses.csv --email`.
It skips anyone who already has a team, so running it again is safe. Then point the site's signup
buttons at /register and close the form.

## Oracle Cloud Always Free

* Shape `VM.Standard.A1.Flex`, 2 OCPU / 12 GB, Ubuntu 24.04 (aarch64). Paste `deploy/cloud-init.sh`
  into the cloud-init box and the server installs itself on first boot (no SSH needed).
* Open ports 80 and 443: the instance's subnet > security list > add ingress rules for TCP 80 and 443
  from 0.0.0.0/0. setup.sh opens them in the server's own firewall.
* The bot image (numpy, PokerKit) runs on Arm; tested here under arm64 emulation.
* Night length on 2 cores: ~5-10 minutes for 60 typical teams; about 5 hours if every bot used
  its whole time bank (still done before morning).
* "Out of host capacity" when creating it: try another availability domain, or retry later.
* Oracle may reclaim an Always Free server that looks idle over 7 days (95th-percentile CPU, network
  and, on A1, memory all under 20%). Short nightly runs may not keep it above that, so keep the
  backups (/srv/league/backups) and be ready to move to a $20-24/month server if it is reclaimed.

## Day-to-day

```bash
ssh root@SERVER_IP
systemctl status league-web league-nightly.timer      # running? next nightly run?
journalctl -u league-nightly -n 50                    # last night's log
sudo -u league /srv/league/venv/bin/python -m league --config /srv/league/config.json leaderboard
sudo -u league /srv/league/venv/bin/python -m league --config /srv/league/config.json token TEAM_ID   # lost token
```

Adding a team by hand (no school email, e.g. a recent grad who emailed league@). In the AWS
"EC2 Instance Connect" terminal:

```bash
sudo -u league -H bash -c 'cd /srv/league/engine && /srv/league/venv/bin/python -m league --config /srv/league/config.json add-team "Team Name" --email them@gmail.com --name "Their Name" --school "Their School"'
```

It emails them their token (add `--teammate-name/--teammate-email` for a pair).

```bash
sudo -u league /srv/league/venv/bin/python -m league --config /srv/league/config.json finals --top 32 --rounds 50
```

Signup only takes school emails (.edu, .ac.xx, .edu.xx and a few known schools). To accept
another school's domain, add it to `extra_school_domains` in /srv/league/config.json and run
`sudo systemctl restart league-web`. Uploads are capped at 20 per team per Pacific day
(`submission.max_per_day`), at least 5 minutes apart.

After the Jan 10 night: `systemctl disable --now league-nightly.timer`, then run the finals command
on Jan 11, 12 and 13 (or once with more rounds).

Backups: the database is copied to /srv/league/backups before every nightly run (14 days kept).
Fallback if the form script is off: export the form responses as CSV and run `import-signups`,
which writes a `tokens.csv` you can mail-merge.
