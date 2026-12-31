"""League Bot for the College Poker Bot League Discord.

What it does (no admin rights, no league secrets):
  * welcomes each new member by name in #welcome
  * /school      pick your school tag (creates the role if your school isn't listed yet)
  * /leaderboard top teams from the public leaderboard
  * /team        one team's rank, score and link
  * /schools     schools playing, with team counts, linking to the school board
  * /next        when the next nightly run, the upload deadline and the finals are
  * /links       sign up, starter kit, rules, upload, lost token
  * posts each night's top 10 in #leaderboard once the new results are out

It only reads the league's public JSON (/api/leaderboard, /api/school-board, /api/schools) over HTTP.
Token comes from DISCORD_TOKEN in the environment (see set-token.sh); it is never stored in the repo.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import aiohttp
import discord
from discord import app_commands
from discord.ext import tasks

log = logging.getLogger("leaguebot")
PT = ZoneInfo("America/Los_Angeles")

API = os.environ.get("LEAGUE_API", "http://127.0.0.1:8080").rstrip("/")
PUBLIC = "https://league.pokerbotleague.com"
SITE = "https://pokerbotleague.com"
STATE = Path(os.environ.get("LEAGUEBOT_STATE", "/srv/league/data/discordbot_state.json"))
WELCOME_CHANNEL = os.environ.get("WELCOME_CHANNEL", "welcome")
RESULTS_CHANNEL = os.environ.get("RESULTS_CHANNEL", "leaderboard")
MOD_CHANNEL = os.environ.get("MOD_CHANNEL", "moderator-only")
HELP_CHANNEL = os.environ.get("HELP_CHANNEL", "help")
COMMANDS_CHANNEL = os.environ.get("COMMANDS_CHANNEL", "bot-commands")
NOT_SCHOOL_ROLES = {"organizer", "moderator", "mod", "admin", "league bot", "server booster"}
MAX_SCHOOL_ROLES = 200
LAST_UPLOAD = datetime(2027, 1, 10, 23, 59, tzinfo=PT)
FINALS = (datetime(2027, 1, 11, tzinfo=PT), datetime(2027, 1, 13, tzinfo=PT))
RED = 0xC8102E


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    return s[:60] or "team"


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def load_state() -> dict:
    try:
        return json.loads(STATE.read_text())
    except Exception:
        return {}


def save_state(st: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st))
    tmp.replace(STATE)


def is_school_role(role: discord.Role) -> bool:
    """School tags are plain roles: no permissions, not managed, not @everyone, not a staff name."""
    return (not role.is_default() and not role.managed and role.permissions.value == 0
            and role.name.lower() not in NOT_SCHOOL_ROLES)


def fmt_score(v) -> str:
    return "–" if v is None else f"{v:+.1f}"


class LeagueBot(discord.Client):
    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True  # needed for the welcome message (privileged intent, on in the dev portal)
        super().__init__(intents=intents, allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False))
        self.tree = app_commands.CommandTree(self)
        self.http_session: aiohttp.ClientSession | None = None
        self._board: dict | None = None
        self._board_at = 0.0

    async def setup_hook(self):
        self.http_session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20))
        register_commands(self)
        await self.tree.sync()
        self.results_watch.start()

    async def close(self):
        if self.http_session:
            await self.http_session.close()
        await super().close()

    async def get_json(self, path: str):
        async with self.http_session.get(API + path) as r:
            r.raise_for_status()
            return await r.json()

    async def board(self, max_age: float = 120) -> dict:
        if self._board is None or time.time() - self._board_at > max_age:
            self._board = await self.get_json("/api/leaderboard")
            self._board_at = time.time()
        return self._board

    # ---------- welcome ----------
    async def on_member_join(self, member: discord.Member):
        if member.bot:
            return
        ch = (discord.utils.get(member.guild.text_channels, name=WELCOME_CHANNEL)
              or discord.utils.get(member.guild.text_channels, name="general"))
        if not ch:
            return
        help_ch = discord.utils.get(member.guild.text_channels, name=HELP_CHANNEL)
        help_ref = help_ch.mention if help_ch else f"#{HELP_CHANNEL}"
        cmd_ch = discord.utils.get(member.guild.text_channels, name=COMMANDS_CHANNEL)
        cmd_ref = cmd_ch.mention if cmd_ch else f"#{COMMANDS_CHANNEL}"
        await ch.send(
            f"Welcome {member.mention}! Pick your school with `/school` (or in Channels & Roles), "
            f"sign up at <{PUBLIC}/register>, and ask anything in {help_ref}.\n"
            f"Check the standings any time with `/leaderboard`. All commands are in {cmd_ref}.")

    # ---------- nightly results post ----------
    @tasks.loop(minutes=10)
    async def results_watch(self):
        try:
            b = await self.board(max_age=0)
        except Exception as e:  # server busy during the nightly run, try again next time
            log.warning("leaderboard fetch failed: %s", e)
            return
        stamp = b.get("updated_at") or b.get("generated_at")
        key = str(b.get("last_night") or "")
        if not key or not b.get("rows"):
            return
        st = load_state()
        if st.get("last_posted_night") is None:  # first start: remember, don't post an old night
            st["last_posted_night"] = key
            save_state(st)
            return
        if st["last_posted_night"] == key:
            return
        for guild in self.guilds:
            ch = discord.utils.get(guild.text_channels, name=RESULTS_CHANNEL)
            if ch and ch.permissions_for(guild.me).send_messages:
                await ch.send(embed=board_embed(b, 10, title=f"Night {b.get('nights', '')} results"))
        st["last_posted_night"] = key
        st["last_stamp"] = stamp
        save_state(st)

    @results_watch.before_loop
    async def _wait_ready(self):
        await self.wait_until_ready()


def link_text(name: str) -> str:
    """Team name for a markdown link label: Discord shows backslash escapes
    literally inside link labels, so drop only the characters that break the link."""
    return name.replace("[", "(").replace("]", ")").replace("`", "'")


def board_embed(b: dict, top: int, title: str = "Leaderboard") -> discord.Embed:
    rows = [r for r in b.get("rows", []) if r.get("rank")][:top]
    lines = []
    for r in rows:
        lines.append(f"**{r['rank']}.** [{link_text(r['team'])}]({PUBLIC}/team/{slug(r['team'])})"
                     f" · {fmt_score(r.get('mbb_per_hand'))}")
    e = discord.Embed(title=title, url=f"{PUBLIC}/leaderboard", color=RED,
                      description="\n".join(lines) or "No results yet.")
    e.set_footer(text="Score = mbb/hand (thousandths of a big blind won per hand)")
    return e


def register_commands(bot: LeagueBot):
    tree = bot.tree

    # ----- /school -----
    async def school_autocomplete(inter: discord.Interaction, current: str):
        roles = [r for r in inter.guild.roles if is_school_role(r)]
        cur = norm(current)
        hits = [r.name for r in roles if cur in norm(r.name)] if cur else [r.name for r in roles]
        return [app_commands.Choice(name=n, value=n) for n in sorted(hits, key=str.lower)[:25]]

    @tree.command(name="school", description="Pick the school tag shown next to your name")
    @app_commands.describe(name="Your school. Start typing; if it isn't listed, type the full name to add it.")
    @app_commands.autocomplete(name=school_autocomplete)
    @app_commands.guild_only()
    async def school(inter: discord.Interaction, name: str):
        name = " ".join(discord.utils.remove_markdown(name).replace("@", "").split())[:40]
        if len(norm(name)) < 2:
            return await inter.response.send_message("That doesn't look like a school name.", ephemeral=True)
        guild, member = inter.guild, inter.user
        schools = [r for r in guild.roles if is_school_role(r)]
        role = next((r for r in schools if norm(r.name) == norm(name)), None)
        created = False
        if role is None:
            if len(schools) >= MAX_SCHOOL_ROLES:
                return await inter.response.send_message(
                    "I can't add more schools right now. Ask in the help channel.", ephemeral=True)
            role = await guild.create_role(name=name, permissions=discord.Permissions.none(),
                                           mentionable=False, reason=f"/school by {member}")
            created = True
        old = [r for r in member.roles if is_school_role(r) and r != role]
        try:
            if old:
                await member.remove_roles(*old, reason="/school")
            await member.add_roles(role, reason="/school")
        except discord.Forbidden:
            return await inter.response.send_message(
                "I couldn't change your tag. The League Bot role needs to sit above the school roles.", ephemeral=True)
        await inter.response.send_message(f"You're tagged **{role.name}**.", ephemeral=True)
        if created:
            mod = discord.utils.get(guild.text_channels, name=MOD_CHANNEL)
            if mod:
                await mod.send(f"New school tag **{role.name}** added by {member.mention} with /school. "
                               f"Rename or delete it in Server Settings > Roles if it's wrong.")

    # ----- /leaderboard -----
    @tree.command(name="leaderboard", description="Top teams on the league leaderboard")
    @app_commands.describe(top="How many teams to show (default 10, max 25)")
    async def leaderboard(inter: discord.Interaction, top: app_commands.Range[int, 1, 25] = 10):
        await inter.response.defer()
        b = await bot.board()
        await inter.followup.send(embed=board_embed(b, top))

    # ----- /team -----
    async def team_autocomplete(inter: discord.Interaction, current: str):
        try:
            b = await bot.board()
        except Exception:
            return []
        cur = norm(current)
        names = [r["team"] for r in b.get("rows", []) if not cur or cur in norm(r["team"])]
        return [app_commands.Choice(name=n[:100], value=n[:100]) for n in names[:25]]

    @tree.command(name="team", description="One team's rank and score")
    @app_commands.autocomplete(name=team_autocomplete)
    async def team(inter: discord.Interaction, name: str):
        await inter.response.defer()
        b = await bot.board()
        rows = b.get("rows", [])
        r = next((x for x in rows if norm(x["team"]) == norm(name)), None) or \
            next((x for x in rows if norm(name) in norm(x["team"])), None)
        if not r:
            return await inter.followup.send(f"No team called **{discord.utils.escape_markdown(name)}** on the leaderboard yet.")
        ranked = sum(1 for x in rows if x.get("rank"))
        e = discord.Embed(title=r["team"], url=f"{PUBLIC}/team/{slug(r['team'])}", color=RED)
        e.add_field(name="Rank", value=f"#{r['rank']} of {ranked}" if r.get("rank") else "Exhibition")
        e.add_field(name="mbb/hand", value=fmt_score(r.get("mbb_per_hand")))
        e.add_field(name="Hands", value=f"{r.get('hands', 0):,}")
        if r.get("school"):
            e.add_field(name="School", value=r["school"])
        await inter.followup.send(embed=e)

    # ----- /schools -----
    @tree.command(name="schools", description="Which schools are playing, with team counts")
    async def schools_cmd(inter: discord.Interaction):
        await inter.response.defer()
        try:
            board = (await bot.get_json("/api/school-board")).get("schools", [])
        except Exception:
            board = None
        if board is not None:
            lines = [f"**{s['rank']}.** {discord.utils.escape_markdown(s['school'])} · {s['score']:+.1f} · "
                     f"{s['teams']} team{'s' if s['teams'] != 1 else ''}" for s in board[:20]]
            more = f"\n…and {len(board) - 20} more" if len(board) > 20 else ""
            title = f"School board: {len(board)} schools"
        else:  # older server without /api/school-board
            board = (await bot.get_json("/api/schools")).get("schools", [])
            lines = [f"**{discord.utils.escape_markdown(s['name'])}** · {s['teams']}" for s in board[:30]]
            more = f"\n…and {len(board) - 30} more" if len(board) > 30 else ""
            title = f"{len(board)} schools playing"
        e = discord.Embed(title=title, url=f"{PUBLIC}/schools", color=RED,
                          description=("\n".join(lines) + more) or "No teams yet.")
        e.set_footer(text="Score = average of each school's top 3 teams (mbb/hand). Ranked teams only.")
        await inter.followup.send(embed=e)

    # ----- /next -----
    @tree.command(name="next", description="When the next nightly run, the upload deadline and the finals are")
    async def next_cmd(inter: discord.Interaction):
        now = datetime.now(PT)
        run = now.replace(hour=2, minute=0, second=0, microsecond=0)
        if run <= now:
            run += timedelta(days=1)
        ts = lambda d: f"<t:{int(d.timestamp())}:F> (<t:{int(d.timestamp())}:R>)"
        lines = []
        if now < LAST_UPLOAD:
            lines.append(f"**Next nightly run:** {ts(run)}")
            lines.append(f"**Last upload:** {ts(LAST_UPLOAD)}")
        lines.append(f"**Finals for the top 32:** <t:{int(FINALS[0].timestamp())}:D> to <t:{int(FINALS[1].timestamp())}:D>")
        await inter.response.send_message("\n".join(lines))

    # ----- /links -----
    @tree.command(name="links", description="Sign up, starter kit, rules, upload and lost token links")
    async def links(inter: discord.Interaction):
        await inter.response.send_message(
            f"**Sign up:** <{PUBLIC}/register>\n**Starter kit:** <{SITE}/kit>\n**Rules:** <{SITE}/rules>\n"
            f"**Upload a bot:** <{PUBLIC}/submit>\n**Lost your token?** <{PUBLIC}/lost-token>\n"
            f"**Leaderboard:** <{PUBLIC}/leaderboard>", ephemeral=True)

    @tree.error
    async def on_error(inter: discord.Interaction, err: app_commands.AppCommandError):
        log.exception("command failed", exc_info=err)
        msg = "Something went wrong reading the league data. Try again in a minute."
        if inter.response.is_done():
            await inter.followup.send(msg, ephemeral=True)
        else:
            await inter.response.send_message(msg, ephemeral=True)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    token = os.environ.get("DISCORD_TOKEN", "").strip()
    if not token:
        raise SystemExit("DISCORD_TOKEN is not set. Run: sudo bash /srv/league/engine/discordbot/set-token.sh")
    LeagueBot().run(token, log_handler=None)


if __name__ == "__main__":
    main()
