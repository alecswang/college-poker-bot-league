# College Poker Bot League

A free poker bot league between colleges. You write a No-Limit Hold'em bot in Python, and every night it plays thousands of hands against bots from other schools. A new leaderboard comes out every morning.

**Preseason:** games every night from Dec 28, last upload Jan 10 at 11:59 PM Pacific, the top 32 over the nights of Jan 8-10 play the finals Jan 11-13.

- Site: https://pokerbotleague.com/
- Starter kit and bot docs: https://pokerbotleague.com/kit/
- Rules: https://pokerbotleague.com/rules/
- Sign up: https://league.pokerbotleague.com/register with your school email (your upload token is emailed there). No school email? Email league@pokerbotleague.com with a few lines on why you want in, and Alex will add you.
- Upload a bot: https://league.pokerbotleague.com/submit
- Leaderboard: https://league.pokerbotleague.com/
- Discord: https://discord.gg/2YMnwurePp
- Bot docs (for you or your coding agent): [starter-kit/BOT_DOCS.md](starter-kit/BOT_DOCS.md)

Uploads: up to 20 per team per day, at least 5 minutes apart.

## Quick start

You need Python 3.9 or newer. Nothing else to install for local testing.

```bash
git clone https://github.com/alecswang/college-poker-bot-league
cd college-poker-bot-league/starter-kit
python localplay.py mybot
```

That plays the starter bot in `mybot/` against 5 house bots for 600 hands. Change `act()` in `mybot/bot.py`, run it again, and watch your score. When you're happy, zip the `mybot` folder (with `bot.py` at the top) and upload it at https://league.pokerbotleague.com/submit with the token you get when you sign up.

## What's in here

| Folder | What it is |
|---|---|
| `starter-kit/` | The starter bot (`mybot/`) and `localplay.py`, a practice table with no dependencies |
| `engine/` | The league's match engine, sandbox, submission checks, nightly scheduler and leaderboard (see `engine/README.md`) |
| `index.html`, `kit/`, `rules/` | The league site, the starter kit page and the rules page, served with GitHub Pages |

The format: 6-max No-Limit Hold'em, blinds 50/100, 100 big-blind stacks reset every hand, every deal replayed 6 times with the seats rotated, 1 second per decision. The full rules are on the [kit page](https://pokerbotleague.com/kit/#rules).

Questions: ask in #help on the Discord.
