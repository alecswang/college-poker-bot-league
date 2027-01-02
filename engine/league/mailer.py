"""Token email: designed HTML (matches pokerbotleague.com) + plain-text fallback, sent over SMTP.

Tokens are never stored in plain text, so a failed send can't be retried with the same token:
the team asks for a new one (/lost-token) or an organizer runs `python -m league token ID --email`.
"""
from __future__ import annotations

import html
import logging
import smtplib
import ssl
import time
from datetime import datetime
from email.message import EmailMessage
from email.utils import make_msgid

from .config import Config

log = logging.getLogger("league.mail")

INK, SOFT, LINE, RED, BLUE = "#16201b", "#5d6862", "#e2e6e3", "#c8262c", "#0d5c43"
FONT = "'Instrument Sans',Helvetica,Arial,sans-serif"


def _first(name: str) -> str:
    return (name or "").strip().split(" ")[0] or "there"


def leave_url(cfg: Config, store, team_id: int) -> str:
    """Per-team link to stop emails or withdraw (signed, so nobody can do it for another team)."""
    return f"{cfg.public_url}/unsubscribe?t={int(team_id)}&s={store.unsub_sig(team_id)}"


def render_token_email(cfg: Config, team_name: str, names: list[str], token: str,
                       existing: bool = False, leave: str = "") -> tuple[str, str, str]:
    """Return (subject, text, html)."""
    m = cfg.mail
    names = [_first(n) for n in names if n] or ["there"]
    hi = "Hi " + " and ".join(names) + ","
    if existing:
        subject = f"New upload token for {team_name}"
        intro = f"Here's a new upload token for {team_name}. The old one no longer works."
    else:
        subject = "Your College Poker Bot League upload token"
        intro = f"You're in. {team_name} is set up for the Preseason of the College Poker Bot League."
    try:
        before = time.time() < datetime.fromisoformat(m.first_games).timestamp()
    except ValueError:
        before = False
    when = "First games run Dec 28 at 2 AM Pacific." if before else "Games run every night at 2 AM Pacific."
    dates = f"{when} You can upload as often as you like until {m.last_upload_text}, and the top 32 play the finals {m.finals_text}. First place gets a seat in the Quant Blueprint bootcamp and a custom poker set, and everyone on the top three teams gets 3 months of EverythingQuant Premium."
    upload, results = cfg.public_url + "/submit", cfg.public_url + "/status"

    text = "\n".join([
        hi, "", intro, "", f"Your upload token: {token}", "",
        "It's your team's password, so keep it private. Paste it on the upload page, and use it to see your match results and hand logs.",
        "", f"Upload your bot: {upload}", f"Your results: {results}", f"Starter kit: {cfg.kit_url}", f"Rules: {cfg.rules_url}",
        f"Discord: {cfg.discord_url}", "", dates, "", "Questions? Just reply to this email.", "", "Alex",
    ] + (["", f"Don't want to take part anymore? Withdraw your team or stop our emails: {leave}"] if leave else []))

    e = html.escape

    def button(label, url, primary=False):
        bg, fg, bd = (RED, "#ffffff", RED) if primary else ("#ffffff", INK, INK)
        return (f'<a href="{e(url)}" style="display:inline-block;background:{bg};color:{fg};border:2px solid {bd};'
                f'font:700 15px/1 {FONT};text-decoration:none;padding:13px 20px;margin:0 8px 10px 0">{e(label)}</a>')

    body = f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light"><title>{e(subject)}</title></head>
<body style="margin:0;padding:0;background:#f2f4f3">
<div style="display:none;max-height:0;overflow:hidden">Your upload token for {e(team_name)} is inside.</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f2f4f3"><tr><td align="center" style="padding:28px 12px">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;background:#ffffff;border:1px solid {LINE}">
<tr><td style="height:6px;background:{RED};font-size:0;line-height:0">&nbsp;</td></tr>
<tr><td style="padding:26px 32px 4px 32px">
  <table role="presentation" cellpadding="0" cellspacing="0"><tr>
    <td style="vertical-align:middle"><img src="{e(cfg.logo_url)}" width="44" height="44" alt="" style="display:block;border:0"></td>
    <td style="vertical-align:middle;padding-left:12px;font:800 18px/1.2 {FONT};color:{INK};letter-spacing:-0.01em">College Poker Bot League</td>
  </tr></table>
  <div style="display:inline-block;background:{BLUE};color:#fff;font:700 13px/1 {FONT};padding:6px 9px;margin-top:18px">Preseason &middot; Dec 28 &ndash; Jan 13</div>
</td></tr>
<tr><td style="padding:14px 32px 0 32px;font:16px/1.55 {FONT};color:{INK}">
  <p style="margin:0 0 12px 0">{e(hi)}</p>
  <p style="margin:0 0 20px 0">{e(intro)}</p>
</td></tr>
<tr><td style="padding:0 32px">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border:2px solid {INK}">
  <tr><td style="padding:14px 16px">
    <div style="font:700 12px/1 {FONT};color:{SOFT};letter-spacing:.08em;text-transform:uppercase">Your upload token</div>
    <div style="font:700 19px/1.3 'SFMono-Regular',Menlo,Consolas,monospace;color:{INK};margin-top:8px;word-break:break-all">{e(token)}</div>
  </td></tr></table>
  <p style="margin:10px 0 22px 0;font:14px/1.5 {FONT};color:{SOFT}">It's your team's password, so keep it private. Paste it on the upload page, and use it to see your match results and hand logs.</p>
</td></tr>
<tr><td style="padding:0 32px 12px 32px">
  {button("Upload your bot", upload, True)}{button("Your results", results)}<br>
  {button("Starter kit", cfg.kit_url)}{button("Rules", cfg.rules_url)}{button("Discord", cfg.discord_url)}
</td></tr>
<tr><td style="padding:6px 32px 26px 32px;font:15px/1.55 {FONT};color:{INK}">
  <p style="margin:0 0 12px 0">{e(dates)}</p>
  <p style="margin:0 0 12px 0">Questions? Just reply to this email.</p>
  <p style="margin:0">Alex</p>
</td></tr>
<tr><td style="border-top:1px solid {LINE};padding:14px 32px;font:12px/1.5 {FONT};color:{SOFT}">
  You got this because you signed up at <a href="{e(cfg.site_url)}" style="color:{SOFT}">{e(cfg.site_url.replace("https://", ""))}</a>.{(' Don&#x27;t want to take part anymore? <a href="' + e(leave) + '" style="color:' + SOFT + '">Withdraw or stop emails</a>.') if leave else ''}
</td></tr>
</table></td></tr></table></body></html>"""
    return subject, text, body


def mail_enabled(cfg: Config) -> bool:
    return bool(cfg.mail.host)


def send(cfg: Config, to: str, subject: str, text: str, html_body: str, cc: list[str] | None = None) -> tuple[str, str]:
    """Send one email through the main SMTP sender, then the fallback one if that fails. Raises if both fail.
    Returns (Message-ID, host that sent it)."""
    m = cfg.mail
    try:
        return _send(m, m.host, m.port, m.username, m.password, to, subject, text, html_body, cc), m.host
    except Exception as first:
        if not m.fallback_host:
            raise
        log.warning("main mail sender failed (%s); trying fallback %s", str(first)[:200], m.fallback_host)
        try:
            return (_send(m, m.fallback_host, m.fallback_port, m.fallback_username, m.fallback_password,
                          to, subject, text, html_body, cc), m.fallback_host)
        except Exception as second:
            raise RuntimeError(f"main: {str(first)[:140]}; fallback: {str(second)[:140]}") from second


def sent_info(r) -> tuple[str, str]:
    """(Message-ID, sender host) from send(); ("", "") when a stand-in sender returns nothing."""
    return (str(r[0] or ""), str(r[1] or "")) if isinstance(r, tuple) and len(r) == 2 else ("", "")


def _send(m, host, port, username, password, to, subject, text, html_body, cc) -> str:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = m.from_addr
    msg["To"] = to
    if cc:
        msg["Cc"] = ", ".join(cc)
    if m.reply_to:
        msg["Reply-To"] = m.reply_to
    msg["Message-ID"] = make_msgid(domain=(m.from_addr.split("@")[-1].strip("> ") or None))
    msg.set_content(text)
    msg.add_alternative(html_body, subtype="html")
    ctx = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(host, port, context=ctx, timeout=30) as s:
            if username:
                s.login(username, password)
            s.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=30) as s:
            if port != 25 or username:
                s.starttls(context=ctx)
            if username:
                s.login(username, password)
            s.send_message(msg)
    return msg["Message-ID"]


def send_signup_notice(cfg: Config, store, team_id: int, source: str = "", test: bool = False) -> tuple[bool, str]:
    """Short plain note to the organizer (cfg.notify_email) about a new signup. Never includes the token."""
    import json
    to = (cfg.notify_email or "").strip()
    if not to or not mail_enabled(cfg):
        return False, "notify off"
    if test:
        name, school, members, total = "Test team", "Test University", [{"name": "Test Person", "email": "test@example.edu"}], 0
    else:
        team = store.team(team_id)
        name, school = team["name"], team["school"] or ""
        members = json.loads(team["members"] or "[]") if "members" in team.keys() else []
        total = len(store.teams())
    subject = f"New league signup: {name}" + (" (test, ignore)" if test else "")
    who = "; ".join(f"{m.get('name', '')} <{m.get('email', '')}>" for m in members)
    lines = [("This is a test of the signup notice. No team was created." if test else "A new team signed up."), "",
             f"Team: {name}", f"School: {school or '-'}", f"Members: {who or '-'}", f"Source: {source or 'direct'}"]
    if not test:
        lines.append(f"Teams so far: {total}")
    lines += ["", f"Traffic and signups: {cfg.public_url}/stats"]
    text = "\n".join(lines)
    body = "<div style=\"font:15px/1.5 Helvetica,Arial,sans-serif;color:#16201b\">" + "".join(
        f"<p style=\"margin:0 0 6px\">{html.escape(l)}</p>" if l else "<br>" for l in lines) + "</div>"
    try:
        send(cfg, to, subject, text, body)
    except Exception as ex:
        log.error("signup notice failed: %s", ex)
        return False, str(ex)
    return True, ""


def send_token_email(cfg: Config, store, team_id: int, token: str, existing: bool = False) -> tuple[bool, str]:
    """Email a team its token (contact on To, teammate on Cc). Returns (sent, error)."""
    import json
    team = store.team(team_id)
    members = json.loads(team["members"] or "[]") if "members" in team.keys() else []
    names = [mb.get("name", "") for mb in members] or [""]
    cc = [mb["email"] for mb in members[1:] if mb.get("email")]
    subject, text, body = render_token_email(cfg, team["name"], names, token, existing, leave_url(cfg, store, team_id))
    if not mail_enabled(cfg):
        store.log_email(team_id, team["contact"], subject, "skipped", "mail not configured")
        return False, "mail not configured"
    try:
        mid, via = sent_info(send(cfg, team["contact"], subject, text, body, cc))
    except Exception as ex:  # keep the error, never the token
        log.error("token email to team %s failed: %s", team_id, ex)
        store.log_email(team_id, team["contact"], subject, "failed", str(ex)[:300])
        return False, str(ex)
    store.log_email(team_id, team["contact"], subject, "sent", "", mid, via)
    return True, ""


def send_leave_notice(cfg: Config, store, team_id: int, what: str, where: str = "the unsubscribe page") -> None:
    """Tell the organizer a team withdrew or stopped emails (never blocks the page)."""
    to = (cfg.notify_email or "").strip()
    if not to or not mail_enabled(cfg):
        return
    team = store.team(team_id)
    subject = f"League: {team['name']} {what}"
    text = f"{team['name']} ({team['school'] or '-'}, {team['contact']}) {what} from {where}.\n\nUndo: league reinstate {team_id}"
    try:
        send(cfg, to, subject, text, "<p>" + html.escape(text).replace("\n", "<br>") + "</p>")
    except Exception as ex:
        log.error("leave notice failed: %s", ex)
