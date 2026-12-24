# College Poker Bot League

A free poker bot league between colleges. You write a No-Limit Hold'em bot in Python, and every night it plays thousands of hands against bots from other schools. A new leaderboard comes out every morning.

**Season 0:** games every night from Dec 28, last upload Jan 10 at 11:59 PM Pacific, top 32 play the finals Jan 11-13.

- Site: https://alecswang.github.io/college-poker-bot-league/
- Starter kit and full rules: https://alecswang.github.io/college-poker-bot-league/kit/
- Sign up: https://docs.google.com/forms/d/e/1FAIpQLSdi8JMDA2ik4-9vwPK_vE-Ps7sT-g4hof765n9TmHNpPSrfYw/viewform
- Discord: https://discord.gg/2YMnwurePp

## Quick start

You need Python 3.9 or newer. Nothing else to install for local testing.

```bash
git clone https://github.com/alecswang/college-poker-bot-league
cd college-poker-bot-league/starter-kit
python localplay.py mybot
```

That plays the starter bot in `mybot/` against 5 house bots for 600 hands. Change `act()` in `mybot/bot.py`, run it again, and watch your score. When you're happy, zip the `mybot` folder (with `bot.py` at the top) and upload it with the token we email you after you sign up.

## What's in here

| Folder | What it is |
|---|---|
| `starter-kit/` | The starter bot (`mybot/`) and `localplay.py`, a practice table with no dependencies |
| `engine/` | The league's match engine, sandbox, submission checks, nightly scheduler and leaderboard (see `engine/README.md`) |
| `index.html`, `kit/` | The league site and the starter kit and rules page, served with GitHub Pages |

The format: 6-max No-Limit Hold'em, blinds 50/100, 100 big-blind stacks reset every hand, every deal replayed 6 times with the seats rotated, 1 second per decision. The full rules are on the [kit page](https://alecswang.github.io/college-poker-bot-league/kit/#rules).

Questions: ask in #help on the Discord.
