# College Poker Bot League: match engine and submission pipeline

Teams upload a poker bot. Each upload is unzipped safely and smoke-tested against house bots.
Every night all working bots play thousands of 6-max No-Limit Hold'em hands against each other
in sandboxes, and a public leaderboard ranks them.

```
league/
  game.py          one hand of NLHE on PokerKit (MIT license), fixed cards so deals can be replayed
  botproc.py       runs one bot process: JSON lines over stdin/stdout, time bank, crash restarts
  sandbox.py       local sandbox (memory/CPU limits, no network) or docker sandbox (production)
  match.py         one table: duplicate seat rotation, per-bot results, hand logs, stderr capture
  submissions.py   upload checks (size, zip safety, layout) + smoke test vs house bots
  nightly.py       nightly scheduler: random tables, every bot one seat per round, parallel workers
  leaderboard.py   mbb/hand with 95% confidence interval, HTML + JSON
  web.py           web app: register, upload, my submissions and matches, leaderboard
  cli.py           python -m league ...
  house_bots/      call, random, starter (fill seats, opponents for smoke tests)
sdk/
  pokerbot.py      Python SDK for players
  starter_bot/     the starter bot players download (bot.py + pokerbot.py + equity.py)
examples/          raise_bot
tests/             unit tests, end-to-end test, benchmark, misbehaving bots
deploy/            runner image, setup script, systemd units, Caddy config, example config
```

## Game format

| | |
|---|---|
| Game | No-Limit Texas Hold'em, 6 seats |
| Blinds / stacks | 50/100, 10,000 chips (100 big blinds), **reset every hand** |
| Seating | duplicate: each deal is played 6 times, every bot moving one seat each time |
| Score | milli-big-blinds won per hand (mbb/hand), ± 95% confidence interval |
| Ranking | last 3 nights; finals are a separate, longer run for the top 32 |
| Per decision | 1 second max |
| Time bank | 100 s per 1,000 hands (average 100 ms per hand); when it runs out the engine checks/folds for the bot for the rest of the match |
| Faults | timeout, crash, junk output or illegal action = engine checks if it can, otherwise folds. A crashed bot is restarted twice per match, then benched. 50 timeouts/illegal actions in a match = benched |
| Sandbox | no network, 1 GB memory, 1 CPU, 64 processes, read-only code |
| Language | Python 3.12 with numpy and pokerkit (the protocol itself is language neutral) |

Why this format: stacks that reset every hand plus duplicate seating make results settle much
faster than sit-and-gos, so a nightly leaderboard is meaningful after a few thousand hands.
In the test suite, six copies of the same bot score exactly 0, which is the duplicate rotation
cancelling card luck (`tests/test_engine.py`). Sit-and-go formats (No Limit, Poker at Berkeley)
measure survival instead; that could be added later as a separate event.

## For players

```bash
pip install pokerkit
python -m league play sdk/starter_bot                      # your bot + 5 house bots, 300 hands
python -m league play mybot house:starter house:call --deals 200 --log logs/
```

Write a bot by subclassing `Bot` in `sdk/pokerbot.py`:

```python
from pokerbot import Bot, call, check, fold, raise_to, run

class MyBot(Bot):
    def act(self, s):                # s = State: hole_cards, board, pot, to_call, legal, history, ...
        if s.can_raise and s.hole_cards[0][0] == s.hole_cards[1][0]:
            return s.clamp_raise(3 * s.pot)      # raise with any pair
        return call() if s.to_call else check()

run(MyBot())
```

Submit a zip with `bot.py` at the top (or inside one folder). Print debug output to stderr only.

### Protocol (v1), for bots without the SDK

One JSON object per line on stdin; answer on stdout with one JSON line, echoing `id`.

```
-> {"type":"start","id":1,"protocol":1,"players":6,"small_blind":50,"big_blind":100,
    "starting_stack":10000,"hands":600,"you":"p3"}
<- {"ready":true,"id":1}                                  (within 10 s)
-> {"type":"hand_start","hand":0,"seat":2,"hole_cards":["As","Kd"],"players":["p1",...],"button":5}
-> {"type":"act","id":2,"hand":0,"street":"preflop","seat":2,"hole_cards":["As","Kd"],"board":[],
    "pot":150,"stacks":[9950,9900,10000,...],"bets":[50,100,0,...],"folded":[false,...],
    "to_call":100,"legal":{"fold":true,"check":false,"call":true,"raise":{"min":200,"max":10000}},
    "history":[{"seat":2,"street":"preflop","action":"raise","amount":300}, ...],
    "players":["p1",...],"time_bank_ms":59000}
<- {"action":"raise","amount":300,"id":2}                 (fold | check | call | raise | allin)
-> {"type":"hand_end","hand":0,"board":[...],"payoffs":[...],"shown":{"2":["As","Kd"]},"history":[...]}
-> {"type":"end"}
```

* Seats: 0 = small blind, 1 = big blind, ..., 5 = button. Heads-up: 0 = big blind, 1 = button/small blind.
* `raise.amount` is the total you will have bet **on this street** after raising (a "raise to").
  It must be between `legal.raise.min` and `legal.raise.max` (= all-in). `bet` is accepted as `raise`.
* Folding when you could check counts as a check. Calling when there is nothing to call counts as a check.
* Opponents have anonymous ids (`p0`..`p5`) that stay the same for the whole match, so opponent
  modelling within a match is possible. All players still in at showdown show their cards.

## Running the league

Teams sign up on the Google Form. A script bound to the form (`deploy/signup-form/Code.gs`) calls
`POST /api/admin/teams` with the admin key, which creates the team (or re-issues the token if the same
person signs up again) and returns a token; the script then emails it from the form owner's Gmail.
The public `/register` page is off by default (`public_registration`). Go-live steps: deploy/SETUP.md.

```bash
pip install -r requirements.txt
export LEAGUE_CONFIG=deploy/config.example.json     # or edit league/config.py defaults
python -m league serve --port 8080                  # web app + background submission checks
python -m league register "Golden Bears" --school Berkeley --contact team@example.edu   # prints the team token
python -m league import-signups responses.csv       # fallback: form CSV export -> teams + tokens.csv
python -m league token TEAM_ID                      # new token for a team that lost theirs
python -m league submit TOKEN mybot.zip && python -m league worker --once
python -m league nightly                            # all active bots; writes data/public/leaderboard_nightly.html
python -m league finals --top 32 --rounds 50        # top 32 on the leaderboard (last 3 nights), label "finals"
python -m league leaderboard --label finals
```

Season plan with this engine: nightly runs from Dec 28 (systemd timer at 2 AM Pacific),
uploads close Jan 10 at 11:59 PM Pacific (`submission.closes_at`), then
`finals --top 32` once a night on Jan 11, 12 and 13 (or one long run).

Every match keeps, per bot: a hand history showing only that bot's own cards plus showdowns
(downloadable by the team), its stderr (last 64 KB), and fault counts. The full log with all
cards stays on the server for disputes.

## Capacity (measured here, 4 vCPU)

* Engine plus messaging: about 12 worker-seconds per 600-hand table with fast bots.
* Default night (10 rounds x 600 hands = 6,000 scored hands per bot): 60 teams = 100 tables,
  about 5 minutes on 4 vCPU with fast bots. Worst case, every bot using its full time bank,
  each table takes 6 minutes, so about 2.5 hours on 4 vCPU or 1.25 hours on 8 vCPU.
* Finals, top 32 x 50 rounds: 300 tables, roughly 15 minutes typical and under 4 hours worst case on 8 vCPU.

## Hosting (prices read on the providers' pages, Dec 24, 2026)

One server runs everything: web app, upload checks and nightly matches, each bot in its own docker
container. Go-live steps, DNS record and the signup email script: **[deploy/SETUP.md](deploy/SETUP.md)**.

| Option | Specs | Price | Notes |
|---|---|---|---|
| DigitalOcean Basic | 4 vCPU, 8 GB | $48/mo | billed per second with a monthly cap |
| Vultr Regular Performance | 4 vCPU, 8 GB | $40/mo ($0.06/hr) | |
| DigitalOcean / Vultr | 2 vCPU, 4 GB | $24 / $20 per month | enough for a small field, little slack |
| Hetzner CPX32 (EU) | 4 vCPU, 8 GB | €30.49-35.99/mo | every plan showed "currently unavailable"; Hetzner has limited new customers since June 2026 |
| Oracle Cloud Always Free | 2 OCPU, 12 GB (Arm) | $0 | free capacity is often hard to get |

## Security model

* **docker mode (production)**: one container per bot per match, `--network none`, read-only
  root filesystem, code mounted read-only, 64 MB `/tmp`, all capabilities dropped,
  `no-new-privileges`, pids limit 64, 1 GB memory, 1 CPU, CPU-time ulimit, user `nobody`.
  For stronger isolation set `sandbox.docker_runtime = "runsc"` (gVisor).
* **local mode (development)**: prlimit memory/CPU/file-size limits and an unprivileged network
  namespace (no network). It does not hide the host's files, so use it only for your own bots.
* Uploads: max 50 MB zip / 200 MB unzipped / 2,000 files, no absolute paths, `..` or symlinks,
  one upload per 5 minutes per team. Team tokens are stored hashed.
* Tested with hostile bots (`tests/bad_bots/`): crash, slow, illegal actions, junk output, 10 MB
  output lines, 4 GB allocation, network access, fork bomb, writing to its own code, never ready,
  import error. All are contained and the table finishes; chips stay zero-sum.

## Tests

```bash
python -m pytest tests/test_engine.py -q        # engine rules, duplicate rotation, crash handling
python tests/e2e.py                             # 11 teams through the web API, checks, a nightly run
python tests/bench.py 24 2 100                  # throughput
```

## How other contests run bots (checked Dec 2026)

* Sequoia's No Limit: Python agents, 1 ms per decision, no network, errors or timeouts fold/check,
  8-bot sit-and-gos, 10,000 iterations per scored tournament ([rules](https://pokerbot.sequoiacap.com/rules.html)).
* MIT Pokerbots engine 2026: heads-up, 1,000 rounds per match, 400-chip stacks, 1/2 blinds,
  60 s game clock per match (`config.py` in github.com/mitpokerbots/engine-2026).
* Poker at Berkeley's platform: Rust engine, JSON-lines bots over stdin/stdout, 1 s per decision,
  late or illegal answers become check/fold, multi-table tournaments, geometric-mean leaderboard
  (README and docs/BOT_PROTOCOL.md in github.com/berkeley-poker-club/berkeley_pokerbots_v1).
  No license file was found in that repository or MIT's engine, so no code was reused; this engine
  is written from scratch on PokerKit (MIT license).
