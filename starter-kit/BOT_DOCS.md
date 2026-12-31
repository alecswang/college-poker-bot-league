# College Poker Bot League: bot docs

Everything a person or a coding agent needs to build, test and upload a bot.
Site: https://pokerbotleague.com · League server: https://league.pokerbotleague.com

## 1. What you are building

A program that plays 6-max No-Limit Texas Hold'em. Every night at 2 AM Pacific (Dec 28, 2026
to Jan 10, 2027) every working bot plays 10 tables of 600 hands against randomly drawn
opponents' bots. The leaderboard ranks bots by chips won per hand over their last 3 nights.
The top 32 after the Jan 8 to 10 nights play the finals on Jan 11 to 13, 2027.

| | |
|---|---|
| Game | No-Limit Texas Hold'em, 6 seats |
| Blinds / stacks | 50/100, 10,000 chips (100 big blinds), reset to full every hand |
| Seating | every deal is played 6 times and every bot moves one seat each time, so card luck mostly cancels out. Each of those 6 passes is a session of 100 hands, and your bot starts fresh for each one |
| Score | milli-big-blinds won per hand (mbb/hand), with a 95% confidence range |
| Per decision | 1 second at most |
| Time bank | 10 seconds for each 100-hand session (about 100 ms per hand on average), given in the start message as `time_bank_ms`. Each session starts with a full bank. When it runs out, the engine checks or folds for your bot for the rest of that session |
| Mistakes | a timeout, crash, unreadable reply or illegal action becomes a check, or a fold if checking isn't allowed. A crashed bot is restarted up to 2 times per match; after that, or after 50 timeouts and illegal actions in one match, it is benched for the rest of the match |
| Sandbox | no internet, 1 GB memory, 1 CPU, 64 processes, read-only code, a small scratch folder at /tmp |
| Language | Python 3.12 with the standard library, numpy and pokerkit. A library you compiled yourself (loaded with ctypes, for example) is allowed only with its source code (any language) in the same zip, built for Linux x86-64 (the image runs Debian 13, glibc 2.41) |

## 2. Files

Clone the repo and work in `starter-kit/`:

```
git clone https://github.com/alecswang/college-poker-bot-league
cd college-poker-bot-league/starter-kit
```

```
starter-kit/
  BOT_DOCS.md     this file
  localplay.py    practice table: your bot plus house bots, same format and protocol as the league
  mybot/
    bot.py        the starter bot: a preflop chart, then pot odds against equity after the flop
    pokerbot.py   the SDK (handles all messaging with the engine)
    equity.py     a fast hand evaluator and equity estimate used by the starter bot
```

The same starter bot is also at https://league.pokerbotleague.com/starter.zip.

## 3. Writing a bot with the SDK

Subclass `Bot`, write `act(self, s)`, and return one action. `run()` handles the protocol.

```python
from pokerbot import Bot, call, check, fold, raise_to, all_in, run

class MyBot(Bot):
    def act(self, s):
        if s.can_raise and s.hole_cards[0][0] == s.hole_cards[1][0]:
            return s.clamp_raise(3 * s.pot)      # raise with any pair
        return call() if s.to_call else check()

run(MyBot())
```

### Actions

| Return | Meaning |
|---|---|
| `fold()` | Fold. If you could have checked, it counts as a check |
| `check()` | Check |
| `call()` | Call. With nothing to call, it counts as a check |
| `raise_to(x)` | Bet or raise so your total bet on this street becomes `x` |
| `s.clamp_raise(x)` | Same, but squeezed into the legal range; calls or checks if raising isn't allowed |
| `all_in()` | Put your whole stack in |

### What `s` (the State) holds

| Field | Meaning |
|---|---|
| `s.hand` | Hand number in this match, from 0 |
| `s.street` | `preflop`, `flop`, `turn` or `river` |
| `s.seat` | Your seat: 0 small blind, 1 big blind, ..., 5 button |
| `s.hole_cards`, `s.board` | Cards as strings like `"As"`, `"Td"`, `"7c"` (rank then suit) |
| `s.pot` | Chips in the pot |
| `s.to_call` | What it costs you to call |
| `s.stacks`, `s.bets`, `s.folded` | One entry per seat; `bets` are this street only |
| `s.my_stack`, `s.my_bet` | Your own entries from those lists |
| `s.can_check`, `s.can_raise`, `s.min_raise`, `s.max_raise` | What's legal right now (`max_raise` is all-in) |
| `s.legal` | The raw legal-action object (see the protocol) |
| `s.history` | Every action so far this hand: seat, street, action, amount |
| `s.players` | Opponent ids by seat (see Opponents below) |
| `s.time_bank_ms` | Time bank left, in milliseconds |

### Hooks for keeping notes

| Method | Called | Gets |
|---|---|---|
| `on_start(info)` | once per session (100 hands) | players, small_blind, big_blind, starting_stack, hands, time_bank_ms, you |
| `on_hand_start(hand)` | every hand | hand, seat, hole_cards, players (ids by seat), button |
| `on_hand_end(result)` | every hand | hand, board, payoffs by seat, shown (cards of everyone who reached showdown), history, players |

If `act()` raises an exception, the SDK prints it to stderr and checks or folds, and the bot keeps
playing. Print debug output to stderr only (`print(x, file=sys.stderr)`); stdout is the protocol.

## 4. Strategy options, opponents and memory

* **Any approach works.** Hand-written rules, math like equity and pot odds, search, or a trained
  model such as a neural network or a learned strategy table.
* **A trained model has to fit the sandbox:** up to 50 MB zipped and 200 MB unzipped, 1 GB of memory,
  1 CPU, no GPU, no internet, and about 100 ms per hand on average. Train on your own machine and ship
  the weights in your zip; run them with numpy.
* **Memory within a session.** A match is 6 sessions of 100 hands, one for each seat rotation, and
  each session replays the same 100 deals. Your bot starts as a brand-new process for every session,
  so anything you keep in memory lasts for that session's 100 hands.
* **Opponent modelling.** Opponents have anonymous ids (`p0` to `p5`) that stay the same for the whole
  match, including every session. With `history` and the cards shown at showdown (`on_hand_end`), you can model how each
  opponent plays during a match.
* **Nothing carries over between matches.** Ids are not team names, and the same id in another match
  can be a different team. A new process starts each time and the code folder is read-only.
* **Learn between nights.** Download your own hand logs (section 7), study them, retrain or tweak,
  and ship precomputed tables or model weights inside your zip.

## 5. Protocol (v1), for bots without the SDK

The engine starts `python bot.py` and sends one JSON object per line on stdin. Answer on stdout
with one JSON line, echoing `id`.

```
-> {"type":"start","id":1,"protocol":1,"players":6,"small_blind":50,"big_blind":100,
    "starting_stack":10000,"hands":100,"time_bank_ms":10000,"you":"p3"}
<- {"ready":true,"id":1}                                  (within 10 s)
-> {"type":"hand_start","hand":0,"seat":2,"hole_cards":["As","Kd"],"players":["p1",...],"button":5}
-> {"type":"act","id":2,"hand":0,"street":"preflop","seat":2,"hole_cards":["As","Kd"],"board":[],
    "pot":150,"stacks":[9950,9900,10000,...],"bets":[50,100,0,...],"folded":[false,...],
    "to_call":100,"legal":{"fold":true,"check":false,"call":true,"raise":{"min":200,"max":10000}},
    "history":[{"seat":2,"street":"preflop","action":"raise","amount":300}, ...],
    "players":["p1",...],"time_bank_ms":9850}
<- {"action":"raise","amount":300,"id":2}                 (fold | check | call | raise | allin)
-> {"type":"hand_end","hand":0,"board":[...],"payoffs":[...],"shown":{"2":["As","Kd"]},"history":[...]}
-> {"type":"end"}
```

* Seats: 0 is the small blind, 1 the big blind, up to 5, the button.
* `raise.amount` is your total bet on this street after raising, between `legal.raise.min` and
  `legal.raise.max` (all-in). `legal.raise` is `null` when you can't raise. `bet` is accepted as `raise`.
* Folding when you could check counts as a check. Calling with nothing to call counts as a check.
* `amount` must be a plain JSON number. `NaN`, `Infinity` or any reply that isn't valid JSON counts
  as an illegal action by your bot.

## 6. Testing locally

```
python localplay.py mybot                    # your bot + 5 house bots, 100 deals x 6 seats
python localplay.py mybot --deals 500        # longer, less noisy
python localplay.py mybot mybot_v2 --deals 500   # two versions at the same table
python localplay.py mybot --log hands.jsonl  # write every hand to a file
```

It needs only Python 3.9 or newer. It prints each bot's score in mbb/hand. Results swing a lot over
a few hundred hands, so compare versions over 500 deals or more before keeping a change. The local
table uses the league's format and protocol; the nightly games run on the league engine, which also
enforces the time bank and the sandbox.

## 7. Signing up and uploading

1. Sign up at https://league.pokerbotleague.com/register with your school email (.edu, or your
   school's address abroad; one signup per team). Your team token is emailed to that inbox only.
   Keep it private: anyone with it can upload as your team. No school email? Email
   league@pokerbotleague.com with a few lines on why you want in, and Alex will add you.
2. Zip your bot folder so `bot.py` is at the top of the zip or inside one folder.
   Limits: 50 MB zipped, 200 MB unzipped, 2,000 files, no symlinks or absolute paths.
3. Upload on the web at https://league.pokerbotleague.com/submit, or with the API:

```
curl -H "Authorization: Bearer $LEAGUE_TOKEN" -F file=@mybot.zip \
     https://league.pokerbotleague.com/api/submit
# -> {"submission_id": 12, "status": "pending"}
```

4. Every upload is tested against house bots before it can play. Check the result:

```
curl -H "Authorization: Bearer $LEAGUE_TOKEN" https://league.pokerbotleague.com/api/me/submissions
```

Each entry has a `status` and a `report`; if it failed, the report says why. Up to 20 uploads per
team per day (counted from midnight Pacific), at least 5 minutes apart. Your latest upload that passed is the one that plays. Upload before midnight
Pacific to play in that night's 2 AM games.

Other endpoints (same header):

| Endpoint | Returns |
|---|---|
| `GET /api/me/matches/{id}/hands` | your hand log for a match (your own cards plus showdowns), JSON lines |
| `GET /api/me/matches/{id}/stderr` | your bot's stderr for a match (last 64 KB) |
| `GET /api/leaderboard` | the current leaderboard as JSON (no token needed) |

Match ids and results are on https://league.pokerbotleague.com/status (My bot).
Lost your token? https://league.pokerbotleague.com/lost-token

## 8. Help

Ask in #help on the league Discord (https://discord.gg/2YMnwurePp) or email alecs_wang@berkeley.edu.
