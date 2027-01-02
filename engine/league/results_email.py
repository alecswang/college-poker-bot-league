"""Daily results email: the night 1 template (bot-league/emails/night1/make_results_email.py), sent from the
server after each nightly run. One email per ranked team, contact on To, teammate on Cc.

Who gets one: teams that played that night and have a rank. Exhibition teams (no rank), teams that stopped
emails and withdrawn teams are skipped. A team never gets the same night twice (checked in the emails log).

The 9 AM PT timer runs `league results-email --auto`. It only sends when config results_email_auto is true;
otherwise it writes the batch to data/results_preview/night_N/ and sends nothing.
"""
from __future__ import annotations

import html
import json
import logging
import time
from pathlib import Path

from .config import Config
from .leaderboard import all_nights, night_entry, team_path
from .mailer import FONT, INK, LINE, RED, SOFT, BLUE, _first, leave_url, mail_enabled, send, sent_info

log = logging.getLogger("league.results")
e = html.escape


def subject_prefix(night: int) -> str:
    return f"Night {night} results:"


def render(cfg: Config, names: list[str], team: str, night: int, rank: int, of: int, score: str,
           leave: str = "", team_url: str = "") -> tuple[str, str, str]:
    """(subject, text, html). With a team page link, the team's result card is the centrepiece (it opens the
    page) with share buttons under it; without one, two plain stat boxes."""
    from urllib.parse import quote
    hi = "Hi " + " and ".join(names) + ","
    subject = f"{subject_prefix(night)} {team} is #{rank}"
    pre = f"{team} is #{rank} of {of} after Night {night}."
    intro = f"Night {night} ran at 2 AM PT. {team} finished #{rank} of {of}, at {score} mbb/hand."
    more = "Standings and every table's full hand history are on the Leaderboard at PokerBotLeague.com."
    dates = (f"You can upload new versions until {cfg.mail.last_upload_text.replace(' Pacific', ' PT')}. "
             f"Bots play every night at 2 AM PT, and the top 32 play the finals Jan 11-13.")
    lb = cfg.public_url + "/"

    def stat(label, value, color=INK):
        return (f'<td width="50%" style="padding:14px 16px;vertical-align:top">'
                f'<div style="font:700 12px/1 {FONT};color:{SOFT};letter-spacing:.08em;text-transform:uppercase">{e(label)}</div>'
                f'<div style="font:800 28px/1.2 {FONT};color:{color};margin-top:8px">{e(value)}</div></td>')

    def button(label, href, main=False):
        style = (f"background:{RED};color:#ffffff;border:2px solid {RED}" if main else
                 f"background:#ffffff;color:{INK};border:2px solid {INK}")
        return (f'<td style="padding:0 8px 8px 0"><a href="{e(href)}" target="_blank" '
                f'style="display:inline-block;{style};font:700 14px/1 {FONT};text-decoration:none;padding:11px 16px;border-radius:999px">'
                f'{e(label)}</a></td>')

    if team_url:
        base = team_url.split("?", 1)[0]
        card = f"{base}/card.jpg?night={night}&v=3"
        png = f"{base}/card.png?night={night}&v=3"
        post = f"{team} is #{rank} of {of} after Night {night} of the College Poker Bot League."
        li = "https://www.linkedin.com/sharing/share-offsite/?url=" + quote(team_url, safe="")
        xs = "https://x.com/intent/tweet?text=" + quote(post, safe="") + "&url=" + quote(team_url, safe="")
        centre = f"""<tr><td style="padding:0 32px">
  <a href="{e(team_url)}" target="_blank" style="text-decoration:none"><img src="{e(card)}" width="496" alt="{e(team)}: #{rank} of {of} after Night {night}, {e(score)} mbb/hand" style="display:block;width:100%;max-width:496px;height:auto;border:0"></a>
  <table role="presentation" cellpadding="0" cellspacing="0" style="margin-top:14px"><tr>
    {button("Share on LinkedIn", li, True)}{button("Share on X", xs)}{button("Download", png)}
  </tr></table>
</td></tr>"""
    else:
        centre = f"""<tr><td style="padding:0 32px">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border:2px solid {INK}"><tr>
    {stat("Leaderboard", f"#{rank} of {of}", RED if rank <= 3 else INK)}
    {stat("Score (mbb/hand)", score)}
  </tr></table>
</td></tr>"""
    more_html = e(more).replace("Leaderboard at PokerBotLeague.com",
                                f'<a href="{e(lb)}" style="color:{BLUE}">Leaderboard</a> at PokerBotLeague.com')
    body = f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light"><title>{e(subject)}</title></head>
<body style="margin:0;padding:0;background:#f2f4f3">
<div style="display:none;max-height:0;overflow:hidden">{e(pre)}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f2f4f3"><tr><td align="center" style="padding:28px 12px">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;background:#ffffff;border:1px solid {LINE}">
<tr><td style="padding:28px 32px 0 32px">
  <table role="presentation" cellpadding="0" cellspacing="0"><tr>
    <td style="vertical-align:middle"><img src="{e(cfg.logo_url)}" width="40" height="40" alt="" style="display:block;border:0"></td>
    <td style="vertical-align:middle;padding-left:12px">
      <div style="font:800 17px/1.2 {FONT};color:{INK};letter-spacing:-0.01em">College Poker Bot League</div>
      <div style="font:13px/1.3 {FONT};color:{SOFT};margin-top:3px">Preseason &middot; Night {night} results</div>
    </td>
  </tr></table>
</td></tr>
<tr><td style="padding:24px 32px 0 32px;font:16px/1.55 {FONT};color:{INK}">
  <p style="margin:0 0 12px 0">{e(hi)}</p>
  <p style="margin:0 0 20px 0">{e(intro)}</p>
</td></tr>
{centre}
<tr><td style="padding:16px 32px 26px 32px;font:15px/1.55 {FONT};color:{INK}">
  <p style="margin:0 0 12px 0">{more_html}</p>
  {f'<p style="margin:0 0 12px 0">Every night&#x27;s results are on <a href="{e(team_url)}" style="color:{BLUE}">your team page</a>.</p>' if team_url else ''}
  <p style="margin:0 0 12px 0">{e(dates)}</p>
  <p style="margin:0 0 12px 0">Questions? Just reply to this email.</p>
  <p style="margin:0">Alex</p>
</td></tr>
<tr><td style="border-top:1px solid {LINE};padding:14px 32px;font:12px/1.5 {FONT};color:{SOFT}">
  You got this because you signed up at PokerBotLeague.com.{(' Don&#x27;t want these? <a href="' + e(leave) + '" style="color:' + SOFT + '">Stop emails</a>.') if leave else ''}
</td></tr>
</table></td></tr></table></body></html>"""
    text = "\n".join([hi, "", intro, "", more]
                     + ([f"Your result card and every night's results are on your team page: {team_url}"] if team_url else [])
                     + ["", dates, "", "Questions? Just reply to this email.", "", "Alex"]
                     + (["", f"Don't want these emails? {leave}"] if leave else []))
    return subject, text, body


def build_batch(store, cfg: Config, night_id: int | None = None, team_link: bool = False) -> dict:
    """Everything the run would send for one night (default: the latest finished night), plus who is skipped and why."""
    nights = all_nights(store, "nightly", cfg.game.big_blind, cfg.nightly.board_window_nights)
    if not nights:
        return {"night": None, "emails": [], "skipped": []}
    night = next((n for n in nights if n["night"] == night_id), None) if night_id else nights[-1]
    if not night:
        raise SystemExit(f"night {night_id} not found or not finished")
    nid = night["night"]
    with store.conn() as c:
        already = {r[0] for r in c.execute("SELECT DISTINCT team_id FROM emails WHERE status='sent' AND subject LIKE ?",
                                           (subject_prefix(nid) + "%",))}
    emails, skipped = [], []
    for a in night["rows"]:
        team = store.team(a["team_id"])
        x = night_entry(night, a["team_id"])
        why = ("exhibition (unranked)" if not x["rank"] else "stopped emails" if team["email_optout"] else
               "withdrawn" if team["disabled"] else "no email" if not team["contact"] else
               "already sent" if team["id"] in already else "")
        if why:
            skipped.append({"team_id": team["id"], "team": team["name"], "rank": x["rank"], "why": why})
            continue
        members = json.loads(team["members"] or "[]")
        names = [_first(m.get("name", "")) for m in members if m.get("name")] or ["there"]
        cc = [m["email"] for m in members[1:] if m.get("email") and m["email"].lower() != team["contact"].lower()]
        url = cfg.public_url + team_path(team["id"], team["name"]) + f"?night={nid}" if team_link else ""
        subject, text, body = render(cfg, names, team["name"], nid, x["rank"], x["of"], f"{x['mbb']:+.1f}",
                                     leave_url(cfg, store, team["id"]), url)
        emails.append({"team_id": team["id"], "team": team["name"], "rank": x["rank"], "of": x["of"],
                       "to": team["contact"], "cc": cc, "subject": subject, "text": text, "html": body})
    return {"night": nid, "started_at": night["started_at"], "emails": emails, "skipped": skipped}


def write_preview(batch: dict, out: Path) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    lines = [f"Night {batch['night']}: {len(batch['emails'])} emails, {len(batch['skipped'])} skipped", ""]
    lines += [f"#{m['rank']:>3} of {m['of']}  {m['team']}  ->  {m['to']}" + (f" (cc {', '.join(m['cc'])})" if m["cc"] else "")
              for m in batch["emails"]]
    lines += ["", "Skipped:"] + [f"  {s['team']}: {s['why']}" for s in batch["skipped"]]
    (out / "summary.txt").write_text("\n".join(lines) + "\n")
    if batch["emails"]:
        (out / "sample.html").write_text(batch["emails"][0]["html"])
        (out / "sample.txt").write_text(batch["emails"][0]["subject"] + "\n\n" + batch["emails"][0]["text"])
    return out


def send_batch(store, cfg: Config, batch: dict, pause: float = 0.6) -> tuple[int, int]:
    if not mail_enabled(cfg):
        raise SystemExit("mail is not configured")
    ok = bad = 0
    for m in batch["emails"]:
        try:
            mid, via = sent_info(send(cfg, m["to"], m["subject"], m["text"], m["html"], m["cc"]))
            store.log_email(m["team_id"], m["to"], m["subject"], "sent", "", mid, via)
            ok += 1
        except Exception as ex:
            log.error("results email to team %s failed: %s", m["team_id"], ex)
            store.log_email(m["team_id"], m["to"], m["subject"], "failed", str(ex)[:300])
            bad += 1
        time.sleep(pause)
    return ok, bad


def run(store, cfg: Config, night_id: int | None = None, send_now: bool = False, auto: bool = False,
        only: list[int] | None = None, max_age_hours: float = 20) -> str:
    batch = build_batch(store, cfg, night_id, cfg.results_email_team_link)
    if batch["night"] is None:
        return "no finished nights"
    if only:
        batch["emails"] = [m for m in batch["emails"] if m["team_id"] in only]
    prev = write_preview(batch, cfg.data / "results_preview" / f"night_{batch['night']}")
    head = f"night {batch['night']}: {len(batch['emails'])} to send, {len(batch['skipped'])} skipped (preview in {prev})"
    if auto:
        if not cfg.results_email_auto:
            return head + "; automatic sending is off (config results_email_auto), nothing sent"
        if time.time() - (batch["started_at"] or 0) > max_age_hours * 3600:
            return head + f"; night is older than {max_age_hours:.0f} hours (did last night's run fail?), nothing sent"
        send_now = True
    if not send_now:
        return head + "; dry run, nothing sent"
    ok, bad = send_batch(store, cfg, batch)
    return head + f"; sent {ok}, failed {bad}"
