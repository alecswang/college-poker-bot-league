"""League Bot for the College Poker Bot League Discord.

What it does (no admin rights, no league secrets):
  * welcomes each new member by name in #welcome
  * school tags: one message in #pick-your-school with menus and buttons to claim, change or drop a
    school tag (turned on by the file school_panel_on next to the state file; until then /school does it)
  * /leaderboard top teams from the public leaderboard
  * /team        one team's rank, score and link
  * /schools     schools playing, with team counts, linking to the school board
  * /scrim       play two teams' current bots right now (practice, not scored)
  * /link        link yourself to your team (later teammates need a ✅ from someone linked); /unlink
  * /next        when the next nightly run, the upload deadline and the finals are
  * /links       sign up, starter kit, rules, upload, lost token
  * posts each night's top 10 in #leaderboard once the new results are out

It only reads the league's public JSON (/api/leaderboard, /api/school-board, /api/schools, /api/school-tags) over HTTP.
Token comes from DISCORD_TOKEN in the environment (see set-token.sh); it is never stored in the repo.
"""
from __future__ import annotations

import asyncio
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
PICK_CHANNEL = os.environ.get("PICK_CHANNEL", "pick-your-school")
PANEL_FLAG = Path(os.environ.get("SCHOOL_PANEL_FLAG", str(STATE.parent / "school_panel_on")))
PANEL_TEXT = ("**Pick your school**\n"
              "Choose your school from the menu below to get its tag next to your name. "
              "Picking another school swaps your tag.\n"
              "Not in the list? Press **Add my school** and type its name. Press **Remove my tag** to drop it.")
SCRIM_KEY = Path(os.environ.get("SCRIM_KEY_FILE", str(STATE.parent / "scrim.key")))
SCRIM_COOLDOWN = 15 * 60   # seconds between scrims for one person
LINK_APPROVAL_TTL = 2 * 86400
APPROVE = "✅"
MAX_MENUS = 4  # 4 menus of 25 schools, plus one row of buttons (Discord allows 5 rows)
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
        self.add_view(SchoolPanel([]))  # buttons and menus keep working after a restart
        self.results_watch.start()
        self.panel_watch.start()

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
        pick_ch = discord.utils.get(member.guild.text_channels, name=PICK_CHANNEL)
        if panel_on() and pick_ch:
            school_line = f"Pick your school in {pick_ch.mention}, "
        else:
            school_line = "Pick your school with `/school` (or in Channels & Roles), "
        await ch.send(
            f"Welcome {member.mention}! {school_line}"
            f"sign up at <{PUBLIC}/register>, and ask anything in {help_ref}.\n"
            f"Check the standings any time with `/leaderboard`. All commands are in {cmd_ref}.")

    # ---------- /link approvals: a linked teammate reacts ✅ ----------
    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent):
        if str(payload.emoji) != APPROVE or payload.user_id == (self.user.id if self.user else 0):
            return
        st = load_state()
        pend = st.get("pending_links", {}).get(str(payload.message_id))
        if not pend:
            return
        tid = str(pend["team_id"])
        if payload.user_id not in st.get("links", {}).get(tid, []):
            return  # only someone already linked to that team can approve
        st["pending_links"].pop(str(payload.message_id), None)
        set_link(st, pend["user_id"], tid)
        save_state(st)
        ch = self.get_channel(payload.channel_id)
        if ch:
            try:
                msg = await ch.fetch_message(payload.message_id)
                await msg.edit(content=f"<@{pend['user_id']}> is now linked to **{discord.utils.escape_markdown(pend['team'])}**"
                                       f" (approved by <@{payload.user_id}>).")
            except discord.HTTPException:
                pass

    # ---------- school-tag panel ----------
    async def school_names(self, guild: discord.Guild) -> list[str]:
        """League school names plus school roles that already exist, one per school, A to Z."""
        try:
            league = (await self.get_json("/api/school-tags")).get("schools", [])
        except Exception as e:
            log.warning("school-tags fetch failed: %s", e)
            league = []
        seen, names = set(), []
        for n in [r.name for r in guild.roles if is_school_role(r)] + league:
            k = norm(n)
            if len(k) >= 2 and k not in seen:
                seen.add(k)
                names.append(n[:100])
        return sorted(names, key=str.lower)

    async def refresh_panel(self, guild: discord.Guild, force: bool = False):
        """Post the panel once, then keep its menus in step with the school list."""
        if not panel_on():
            return
        ch = discord.utils.get(guild.text_channels, name=PICK_CHANNEL)
        if not ch or not ch.permissions_for(guild.me).send_messages:
            return
        names = await self.school_names(guild)
        st = load_state()
        panel = st.setdefault("panels", {}).get(str(guild.id), {})
        view = SchoolPanel(names)
        msg = None
        if panel.get("message_id") and panel.get("channel_id") == ch.id:
            try:
                msg = await ch.fetch_message(panel["message_id"])
            except discord.NotFound:
                msg = None
        if msg is None:
            msg = await ch.send(PANEL_TEXT, view=view)
            try:
                await msg.pin(reason="school tag picker")
            except discord.HTTPException:
                pass  # pinning needs Manage Messages; the channel is read-only anyway
        elif force or panel.get("names") != names or msg.content != PANEL_TEXT:
            await msg.edit(content=PANEL_TEXT, view=view)
        st["panels"][str(guild.id)] = {"channel_id": ch.id, "message_id": msg.id, "names": names}
        save_state(st)

    @tasks.loop(minutes=15)
    async def panel_watch(self):
        for guild in self.guilds:
            try:
                await self.refresh_panel(guild)
            except Exception as e:
                log.warning("school panel refresh failed: %s", e)

    @panel_watch.before_loop
    async def _wait_ready_panel(self):
        await self.wait_until_ready()

    # ---------- nightly results post ----------
    @tasks.loop(minutes=10)
    async def results_watch(self):
        try:
            b = await self.board(max_age=0)
        except Exception as e:  # server busy during the nightly run, try again next time
            log.warning("leaderboard fetch failed: %s", e)
            return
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
        try:
            hl = await self.get_json(f"/api/night/{key}/highlights")
        except Exception as e:
            log.warning("highlights fetch failed: %s", e)
            hl = None
        posted = False
        for guild in self.guilds:
            ch = discord.utils.get(guild.text_channels, name=RESULTS_CHANNEL)
            if not ch:
                log.warning("no #%s channel in %s; nightly post skipped", RESULTS_CHANNEL, guild.name)
                continue
            perms = ch.permissions_for(guild.me)
            if not (perms.send_messages and perms.embed_links):
                log.warning("League Bot can't post embeds in #%s (send=%s embed=%s); nightly post skipped",
                            RESULTS_CHANNEL, perms.send_messages, perms.embed_links)
                continue
            links = load_state().get("links", {})
            try:
                await ch.send(content=highlights_text(hl, links)[:2000] or None,
                              embed=board_embed(b, 10, title=f"Night {key} results"))
                posted = True
            except discord.HTTPException as e:
                log.warning("nightly post failed in %s: %s", guild.name, e)
        if posted:
            st = load_state()
            st["last_posted_night"] = key
            st["last_stamp"] = b.get("updated_at")
            save_state(st)

    @results_watch.before_loop
    async def _wait_ready(self):
        await self.wait_until_ready()


def set_link(st: dict, user_id: int, team_id) -> None:
    """Link one Discord member to one team (moving them off any other team)."""
    links = st.setdefault("links", {})
    for k in list(links):
        links[k] = [u for u in links[k] if u != user_id]
        if not links[k]:
            links.pop(k)
    links.setdefault(str(team_id), []).append(user_id)


def linked_team(st: dict, user_id: int) -> str | None:
    return next((k for k, v in st.get("links", {}).items() if user_id in v), None)


def panel_on() -> bool:
    return PANEL_FLAG.exists()


def _menu_label(chunk: list[str], whole: bool) -> str:
    if whole:
        return "Choose your school"
    a, b = chunk[0][:1].upper(), chunk[-1][:1].upper()
    if a == b:  # several menus can start with the same letter, so name the first and last school
        return f"{chunk[0][:30]} to {chunk[-1][:30]}"
    return f"Schools {a} to {b}"


async def give_school(inter: discord.Interaction, name: str, how: str):
    """Swap the member's school tag to `name`, creating the role if it doesn't exist yet."""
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
                                       mentionable=False, reason=f"school tag by {member}")
        created = True
    old = [r for r in member.roles if is_school_role(r) and r != role]
    try:
        if old:
            await member.remove_roles(*old, reason=how)
        if role not in member.roles:
            await member.add_roles(role, reason=how)
    except discord.Forbidden:
        return await inter.response.send_message(
            "I couldn't change your tag. The League Bot role needs to sit above the school roles.", ephemeral=True)
    await inter.response.send_message(f"You're tagged **{role.name}**.", ephemeral=True)
    if created:
        mod = discord.utils.get(guild.text_channels, name=MOD_CHANNEL)
        if mod:
            await mod.send(f"New school tag **{role.name}** added by {member.mention} ({how}). "
                           f"Rename or delete it in Server Settings > Roles if it's wrong.")
        bot = inter.client
        if isinstance(bot, LeagueBot):
            try:
                await bot.refresh_panel(guild)
            except Exception as e:
                log.warning("school panel refresh failed: %s", e)


class SchoolMenu(discord.ui.Select):
    def __init__(self, i: int, chunk: list[str], whole: bool):
        opts = [discord.SelectOption(label=n, value=n) for n in chunk] or \
               [discord.SelectOption(label="No schools yet", value="")]
        super().__init__(custom_id=f"school:pick:{i}", placeholder=_menu_label(chunk, whole) if chunk else "Choose your school",
                         min_values=1, max_values=1, options=opts, row=i, disabled=not chunk)

    async def callback(self, inter: discord.Interaction):
        if self.values and self.values[0]:
            await give_school(inter, self.values[0], "school picker")
        else:
            await inter.response.defer()


class AddSchool(discord.ui.Modal, title="Add my school"):
    school = discord.ui.TextInput(label="School name", placeholder="Full name, e.g. University of Toronto",
                                  min_length=2, max_length=40)

    async def on_submit(self, inter: discord.Interaction):
        await give_school(inter, str(self.school.value), "Add my school")


class SchoolPanel(discord.ui.View):
    """The one message in #pick-your-school: up to 4 menus of 25 schools, then Add / Remove buttons."""
    def __init__(self, names: list[str]):
        super().__init__(timeout=None)
        chunks = [names[i:i + 25] for i in range(0, len(names), 25)][:MAX_MENUS] or [[]]
        for i, chunk in enumerate(chunks):
            self.add_item(SchoolMenu(i, chunk, whole=len(chunks) == 1))
        if not names:  # for add_view at start-up: register every menu id so old messages still work
            for i in range(1, MAX_MENUS):
                self.add_item(SchoolMenu(i, [], whole=False))

    @discord.ui.button(label="Add my school", style=discord.ButtonStyle.primary, custom_id="school:add", row=4)
    async def add(self, inter: discord.Interaction, _button: discord.ui.Button):
        await inter.response.send_modal(AddSchool())

    @discord.ui.button(label="Remove my tag", style=discord.ButtonStyle.secondary, custom_id="school:remove", row=4)
    async def remove(self, inter: discord.Interaction, _button: discord.ui.Button):
        old = [r for r in inter.user.roles if is_school_role(r)]
        if not old:
            return await inter.response.send_message("You don't have a school tag.", ephemeral=True)
        try:
            await inter.user.remove_roles(*old, reason="Remove my tag")
        except discord.Forbidden:
            return await inter.response.send_message(
                "I couldn't change your tag. The League Bot role needs to sit above the school roles.", ephemeral=True)
        await inter.response.send_message("Your school tag is removed.", ephemeral=True)


def who(team: str, team_id, links: dict) -> str:
    """Bold team name, plus @mentions of members who linked themselves to it with /link."""
    users = links.get(str(team_id), []) if team_id is not None else []
    tag = " " + " ".join(f"<@{u}>" for u in users[:4]) if users else ""
    return f"**{discord.utils.escape_markdown(team)}**{tag}"


def highlights_text(hl: dict | None, links: dict) -> str:
    """The night's story above the top-10 table: who climbed, who fell, and the biggest pots with replays."""
    if not hl:
        return ""
    out = [f"**Night {hl['night']}: what happened**"]
    for m in hl.get("climbers", [])[:2]:
        out.append(f"📈 {who(m['team'], m['team_id'], links)} climbed from #{m['from']} to #{m['to']}")
    for m in hl.get("fallers", [])[:1]:
        out.append(f"📉 {who(m['team'], m['team_id'], links)} dropped from #{m['from']} to #{m['to']}")
    hands = hl.get("hands", [])[:3]
    if hands:
        out.append("**Biggest pots**")
        for h in hands:
            verb = "beat" if h.get("showdown") else "took it from"
            out.append(f"{h['pot_bb']:g} bb: {who(h['winner'], h['winner_id'], links)} {verb} "
                       f"{who(h['loser'], h['loser_id'], links)} · [replay](<{PUBLIC}{h['url']}>)")
    return "\n".join(out) if len(out) > 1 else ""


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
        await give_school(inter, name, "/school")

    if panel_on():  # the #pick-your-school message replaces /school
        tree.remove_command("school")

    async def board_team_autocomplete(inter: discord.Interaction, current: str):
        try:
            b = await bot.board()
        except Exception:
            return []
        cur = norm(current)
        names = [r["team"] for r in b.get("rows", []) if not cur or cur in norm(r["team"])]
        return [app_commands.Choice(name=n[:100], value=n[:100]) for n in names[:25]]

    async def board_row(name: str):
        rows = (await bot.board()).get("rows", [])
        exact = [r for r in rows if norm(r["team"]) == norm(name)]
        part = [r for r in rows if norm(name) and norm(name) in norm(r["team"])]
        return exact[0] if exact else (part[0] if len(part) == 1 else None)

    # ----- /link, /unlink -----
    @tree.command(name="link", description="Link yourself to your team, so the nightly post can mention you")
    @app_commands.describe(team="Your team's name")
    @app_commands.autocomplete(team=board_team_autocomplete)
    @app_commands.guild_only()
    async def link(inter: discord.Interaction, team: str):
        r = await board_row(team)
        if not r:
            return await inter.response.send_message(
                f"No team called **{discord.utils.escape_markdown(team)}** on the leaderboard yet.", ephemeral=True)
        st = load_state()
        tid, uid = str(r["team_id"]), inter.user.id
        mates = st.get("links", {}).get(tid, [])
        if uid in mates:
            return await inter.response.send_message(f"You're already linked to **{r['team']}**.", ephemeral=True)
        if not mates:  # first person in gets linked right away
            set_link(st, uid, tid)
            save_state(st)
            return await inter.response.send_message(
                f"You're linked to **{discord.utils.escape_markdown(r['team'])}**. Use `/unlink` to undo it.", ephemeral=True)
        now = time.time()
        pend = st.setdefault("pending_links", {})
        for k in [k for k, v in pend.items() if now - v["at"] > LINK_APPROVAL_TTL]:
            pend.pop(k)
        tags = " ".join(f"<@{u}>" for u in mates[:4])
        await inter.response.send_message(
            f"{inter.user.mention} wants to link to **{discord.utils.escape_markdown(r['team'])}**. "
            f"{tags}, react {APPROVE} here if they're on your team.")
        msg = await inter.original_response()
        pend[str(msg.id)] = {"team_id": tid, "team": r["team"], "user_id": uid, "at": now}
        save_state(st)

    @tree.command(name="unlink", description="Remove the link between you and your team")
    @app_commands.guild_only()
    async def unlink(inter: discord.Interaction):
        st = load_state()
        tid = linked_team(st, inter.user.id)
        if not tid:
            return await inter.response.send_message("You're not linked to a team.", ephemeral=True)
        st["links"][tid] = [u for u in st["links"][tid] if u != inter.user.id]
        if not st["links"][tid]:
            st["links"].pop(tid)
        save_state(st)
        await inter.response.send_message("Done, you're no longer linked to a team.", ephemeral=True)

    # ----- /scrim -----
    last_scrim: dict[int, float] = {}

    @tree.command(name="scrim", description="Play two teams' current bots against each other right now")
    @app_commands.describe(team="First team", opponent="Team to play against")
    @app_commands.autocomplete(team=board_team_autocomplete, opponent=board_team_autocomplete)
    @app_commands.guild_only()
    async def scrim(inter: discord.Interaction, team: str, opponent: str):
        wait = SCRIM_COOLDOWN - (time.time() - last_scrim.get(inter.user.id, 0))
        if wait > 0:
            return await inter.response.send_message(
                f"You can start another scrim in {int(wait // 60) + 1} minutes.", ephemeral=True)
        try:
            key = SCRIM_KEY.read_text().strip()
        except OSError:
            return await inter.response.send_message("Scrims aren't available right now.", ephemeral=True)
        await inter.response.defer()
        async with bot.http_session.post(API + "/api/scrim", headers={"x-scrim-key": key},
                                         json={"team": team, "opponent": opponent, "by": str(inter.user)}) as r:
            data = await r.json(content_type=None)
        if data.get("error"):
            return await inter.followup.send(data["error"], ephemeral=True)
        last_scrim[inter.user.id] = time.time()
        a, b = data["a"]["team"], data["b"]["team"]
        ahead = data.get("ahead", 0)
        queue = f" {ahead} ahead in line." if ahead else ""
        await inter.followup.send(f"🃏 Scrim started: **{discord.utils.escape_markdown(a)}** vs "
                                  f"**{discord.utils.escape_markdown(b)}**.{queue} I'll post the result here in a few minutes.")
        channel = inter.channel
        for _ in range(120):  # up to 30 minutes
            await asyncio.sleep(15)
            try:
                async with bot.http_session.get(API + f"/api/scrim/{data['id']}", headers={"x-scrim-key": key}) as r:
                    job = await r.json(content_type=None)
            except Exception:
                continue
            if job.get("status") == "done":
                res = job["result"]
                lines = [f"**Scrim result: {discord.utils.escape_markdown(a)} vs {discord.utils.escape_markdown(b)}**",
                         f"{discord.utils.escape_markdown(a)}: {res['a_mbb']:+.1f} mbb/hand",
                         f"{discord.utils.escape_markdown(b)}: {res['b_mbb']:+.1f} mbb/hand",
                         (f"**{discord.utils.escape_markdown(res['winner'])}** wins over {res['hands']} hands."
                          if res.get("winner") else f"Dead even over {res['hands']} hands."),
                         "Practice only, it doesn't count for the leaderboard. "
                         f"Started by {inter.user.mention}."]
                if res.get("faults"):
                    lines.insert(3, "Timed out or broke the rules at least once: " + ", ".join(res["faults"]) + ".")
                return await channel.send("\n".join(lines))
            if job.get("status") == "failed":
                return await channel.send(f"The scrim between **{a}** and **{b}** couldn't finish. Try again later.")
        await channel.send(f"The scrim between **{a}** and **{b}** is taking too long. Try again later.")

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
