"""Team signup on the league site: /register, /lost-token and the team-name check.

Replaces the Google Form once the server is up. Same fields as the form; team names are unique
(checked as you type and again on submit); the token is shown on screen and emailed.
Abuse protection without a CAPTCHA service: per-IP rate limits, a hidden honeypot field,
email/URL format checks, and a cap on how often a token can be re-sent to one address.
"""
from __future__ import annotations

import html
import re
import threading
import time
from collections import defaultdict, deque
from datetime import datetime

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse

from .config import Config
from .mailer import mail_enabled, send_token_email
from .store import Store

EMAIL_RE = re.compile(r"^[^@\s<>,;\"']{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}$")
LINKEDIN_RE = re.compile(r"^(https?://)?([a-z]{2,3}\.)?linkedin\.com/\S+$", re.I)

CSS = """
:root{--ink:#0e1a40;--soft:#5a6380;--line:#dfe2ea;--red:#d7262e;--blue:#1e47c9}
*{box-sizing:border-box}body{margin:0;background:#fff;color:var(--ink);font:17px/1.55 "Inter Tight",system-ui,sans-serif}
.wrap{max-width:640px;margin:0 auto;padding:28px 20px 60px}
header{display:flex;align-items:center;gap:12px;margin-bottom:22px}header a{text-decoration:none;color:inherit;font-weight:800;font-size:19px;display:flex;align-items:center;gap:12px}
header img{width:40px;height:40px}
h1{font-size:clamp(30px,5vw,42px);line-height:1.05;letter-spacing:-0.02em;margin:0 0 8px}
.season{display:inline-block;background:var(--blue);color:#fff;font-weight:700;font-size:14px;padding:4px 9px;margin-bottom:14px}
p.sub{color:var(--soft);margin:0 0 22px}
fieldset{border:0;border-top:2px solid var(--ink);margin:22px 0 0;padding:14px 0 0}legend{font-weight:800;padding-right:8px}
label{display:block;font-weight:600;font-size:15px;margin:14px 0 5px}label small{color:var(--soft);font-weight:400}
input[type=text],input[type=email],input[type=url]{width:100%;font:inherit;padding:11px 12px;border:2px solid var(--line);background:#fff;color:var(--ink)}
input:focus{outline:none;border-color:var(--blue)}
.hint{font-size:14px;margin-top:4px;min-height:1.2em}.ok{color:#1d7a3a}.bad{color:var(--red)}
.err{background:#fdeced;border-left:4px solid var(--red);padding:10px 14px;margin:0 0 16px;font-weight:600}
.btn{display:inline-flex;align-items:center;justify-content:center;min-height:48px;padding:0 22px;border:2px solid var(--ink);font:700 16px "Inter Tight",system-ui,sans-serif;text-decoration:none;background:#fff;color:var(--ink);cursor:pointer;margin:0 8px 10px 0}
.btn.main{background:var(--red);border-color:var(--red);color:#fff}
.token{border:2px solid var(--ink);padding:14px 16px;margin:18px 0 6px;display:flex;gap:12px;align-items:center;justify-content:space-between;flex-wrap:wrap}
.token code{font:700 19px/1.3 ui-monospace,Menlo,Consolas,monospace;word-break:break-all}
.trap{position:absolute;left:-5000px;width:1px;height:1px;overflow:hidden}
.soft{color:var(--soft);font-size:15px}
"""


def page(cfg: Config, title: str, inner: str) -> HTMLResponse:
    e = html.escape
    return HTMLResponse(f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{e(title)} · College Poker Bot League</title>
<link rel="icon" href="{e(cfg.site_url)}/favicon.svg"><link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Inter+Tight:wght@400;600;700;800&display=swap" rel="stylesheet">
<style>{CSS}</style></head><body><div class="wrap">
<header><a href="{e(cfg.site_url)}"><img src="{e(cfg.site_url)}/favicon.svg" alt="">College Poker Bot League</a></header>
{inner}</div></body></html>""")


class RateLimiter:
    def __init__(self):
        self.hits: dict[str, deque] = defaultdict(deque)
        self.lock = threading.Lock()

    def allow(self, key: str, limit: int, window_s: int) -> bool:
        now = time.time()
        with self.lock:
            q = self.hits[key]
            while q and q[0] < now - window_s:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True


FIELDS = ["team_name", "full_name", "email", "school", "linkedin", "links",
          "teammate_name", "teammate_email", "teammate_school", "teammate_linkedin", "teammate_links"]


def client_ip(req: Request) -> str:
    peer = req.client.host if req.client else "?"
    if peer in ("127.0.0.1", "::1"):  # behind Caddy on the same box
        fwd = req.headers.get("x-forwarded-for", "")
        if fwd:
            return fwd.split(",")[0].strip()
    return peer


def validate(v: dict[str, str]) -> list[str]:
    errs = []
    if not 2 <= len(v["team_name"]) <= 40:
        errs.append("Team name needs 2 to 40 characters.")
    if not v["full_name"]:
        errs.append("Add your full name.")
    if not EMAIL_RE.match(v["email"]):
        errs.append("That email doesn't look right.")
    if not v["school"]:
        errs.append("Add your school.")
    if not LINKEDIN_RE.match(v["linkedin"]):
        errs.append("Add your LinkedIn URL (linkedin.com/in/...).")
    has_mate = any(v[k] for k in ("teammate_name", "teammate_email", "teammate_school", "teammate_linkedin"))
    if has_mate:
        if not v["teammate_name"]:
            errs.append("Add your teammate's name, or clear the teammate fields.")
        if not EMAIL_RE.match(v["teammate_email"]):
            errs.append("Your teammate's email doesn't look right.")
        elif v["teammate_email"].lower() == v["email"].lower():
            errs.append("Your teammate needs their own email.")
        if v["teammate_linkedin"] and not LINKEDIN_RE.match(v["teammate_linkedin"]):
            errs.append("Your teammate's LinkedIn URL doesn't look right.")
    for k in ("links", "teammate_links"):
        if len(v[k]) > 300:
            errs.append("Links are limited to 300 characters.")
    return errs


def install(app: FastAPI, cfg: Config, store: Store):
    limiter = RateLimiter()
    e = html.escape

    def closed() -> bool:
        if not cfg.submission.closes_at:
            return False
        return time.time() > datetime.fromisoformat(cfg.submission.closes_at).timestamp()

    def form_html(v: dict, errors: list[str]) -> str:
        val = lambda k: e(v.get(k, ""))  # noqa: E731
        err = "".join(f'<div class="err">{e(x)}</div>' for x in errors)
        return f"""<span class="season">Season 0 · Dec 28 – Jan 13</span><h1>Sign up your team</h1>
<p class="sub">Solo or a team of 2, from any college. You get your upload token on the next screen and by email.</p>
{err}<form method="post" action="/register" novalidate>
<div class="trap" aria-hidden="true"><label>Website <input type="text" name="website" tabindex="-1" autocomplete="off"></label></div>
<fieldset><legend>Team</legend>
<label for="team_name">Team name <small>(shown on the leaderboard)</small></label>
<input type="text" id="team_name" name="team_name" maxlength="40" required value="{val('team_name')}" autocomplete="off">
<div class="hint" id="name_hint"></div></fieldset>
<fieldset><legend>You</legend>
<label for="full_name">Full name</label><input type="text" id="full_name" name="full_name" maxlength="80" required value="{val('full_name')}" autocomplete="name">
<label for="email">Email</label><input type="email" id="email" name="email" maxlength="120" required value="{val('email')}" autocomplete="email">
<label for="school">School</label><input type="text" id="school" name="school" maxlength="60" required value="{val('school')}">
<label for="linkedin">LinkedIn URL</label><input type="url" id="linkedin" name="linkedin" maxlength="200" required value="{val('linkedin')}" placeholder="linkedin.com/in/...">
<label for="links">Other links <small>(GitHub, X, personal website, optional)</small></label><input type="text" id="links" name="links" maxlength="300" value="{val('links')}">
</fieldset>
<fieldset><legend>Teammate <small style="font-weight:400;color:var(--soft)">(optional)</small></legend>
<label for="teammate_name">Teammate name</label><input type="text" id="teammate_name" name="teammate_name" maxlength="80" value="{val('teammate_name')}">
<label for="teammate_email">Teammate email</label><input type="email" id="teammate_email" name="teammate_email" maxlength="120" value="{val('teammate_email')}">
<label for="teammate_school">Teammate school</label><input type="text" id="teammate_school" name="teammate_school" maxlength="60" value="{val('teammate_school')}">
<label for="teammate_linkedin">Teammate LinkedIn URL</label><input type="url" id="teammate_linkedin" name="teammate_linkedin" maxlength="200" value="{val('teammate_linkedin')}">
<label for="teammate_links">Teammate other links</label><input type="text" id="teammate_links" name="teammate_links" maxlength="300" value="{val('teammate_links')}">
</fieldset>
<p style="margin-top:24px"><button class="btn main" type="submit">Sign up</button></p>
<p class="soft">Already signed up and lost your token? <a href="/lost-token">Get a new one</a>.</p>
</form>
<script>
const f=document.getElementById('team_name'),h=document.getElementById('name_hint');let t;
f.addEventListener('input',()=>{{clearTimeout(t);const n=f.value.trim();if(n.length<2){{h.textContent='';return}}
t=setTimeout(async()=>{{try{{const r=await fetch('/api/team-name?name='+encodeURIComponent(n));const j=await r.json();
h.textContent=j.available?'Available':'That name is taken';h.className='hint '+(j.available?'ok':'bad')}}catch(_){{}}}},300)}});
</script>"""

    @app.get("/register", response_class=HTMLResponse)
    def register_page():
        if not cfg.public_registration or closed():
            return page(cfg, "Sign up", "<h1>Signups are closed</h1><p class=sub>See you next season.</p>")
        return page(cfg, "Sign up", form_html({}, []))

    @app.get("/api/team-name")
    def team_name_check(request: Request, name: str = ""):
        if not limiter.allow("chk:" + client_ip(request), 120, 3600):
            raise HTTPException(429, "slow down")
        n = " ".join(name.split())
        return {"name": n, "available": 2 <= len(n) <= 40 and not store.name_taken(n)}

    @app.post("/register", response_class=HTMLResponse)
    async def register_submit(request: Request):
        if not cfg.public_registration or closed():
            raise HTTPException(403, "signups are closed")
        form = await request.form()
        v = {k: " ".join(str(form.get(k, "")).split())[:300] for k in FIELDS}
        if str(form.get("website", "")).strip():  # honeypot: pretend it worked, store nothing
            return page(cfg, "Signed up", "<h1>Thanks!</h1><p class=sub>Check your email for your token.</p>")
        ip = client_ip(request)
        if not limiter.allow("reg-try:" + ip, 30, 3600):
            return page(cfg, "Sign up", form_html(v, ["Too many tries from your network. Try again in an hour."]))
        errors = validate(v)
        if not errors and store.name_taken(v["team_name"]):
            errors.append(f"The team name \u201c{v['team_name']}\u201d is taken. Pick another one.")
        if errors:
            return page(cfg, "Sign up", form_html(v, errors))
        if not limiter.allow("reg:" + ip, 5, 3600):
            return page(cfg, "Sign up", form_html(v, ["Too many signups from your network. Try again in an hour."]))
        members = [{"name": v["full_name"], "email": v["email"], "school": v["school"],
                    "linkedin": v["linkedin"], "links": v["links"]}]
        if v["teammate_name"]:
            members.append({"name": v["teammate_name"], "email": v["teammate_email"], "school": v["teammate_school"],
                            "linkedin": v["teammate_linkedin"], "links": v["teammate_links"]})
        schools = " / ".join(sorted({m["school"] for m in members if m["school"]}))
        try:
            team_id, token = store.register_team(v["team_name"], schools, v["email"], members)
        except ValueError as ex:
            msg = (f"The team name \u201c{v['team_name']}\u201d is taken. Pick another one." if str(ex) == "name_taken" else
                   "That email is already on a team. Lost your token? Use the link at the bottom to get a new one.")
            return page(cfg, "Sign up", form_html(v, [msg]))
        sent, _ = send_token_email(cfg, store, team_id, token)
        return page(cfg, "You're in", confirmation(v, members, token, sent))

    def confirmation(v, members, token, sent):
        mate = f" and {e(members[1]['email'])}" if len(members) > 1 else ""
        mailed = (f"We also emailed it to {e(v['email'])}{mate}." if sent else
                  "Save it now: we couldn't email it this time.")
        return f"""<span class="season">Season 0 · Dec 28 – Jan 13</span><h1>You're in, {e(v['team_name'])}</h1>
<p class="sub">This is your upload token. It's your team's password, so keep it private.</p>
<div class="token"><code id="tok">{e(token)}</code><button class="btn" style="margin:0" onclick="navigator.clipboard.writeText(document.getElementById('tok').textContent);this.textContent='Copied'">Copy</button></div>
<p class="soft">{mailed}</p>
<p style="margin-top:22px"><a class="btn main" href="/submit">Upload your bot</a><a class="btn" href="{e(cfg.kit_url)}">Starter kit and rules</a><a class="btn" href="{e(cfg.discord_url)}">Discord</a></p>
<p>First games run Dec 28 at 2 AM Pacific. Upload as often as you like until {e(cfg.mail.last_upload_text)}.</p>"""

    @app.get("/lost-token", response_class=HTMLResponse)
    def lost_page():
        return page(cfg, "New token", """<h1>Get a new token</h1>
<p class="sub">Enter the email you signed up with. We'll email your team a new token, and the old one stops working.</p>
<form method="post" action="/lost-token"><label for="email">Email</label><input type="email" id="email" name="email" required>
<p style="margin-top:18px"><button class="btn main" type="submit">Email me a new token</button></p></form>""")

    @app.post("/lost-token", response_class=HTMLResponse)
    def lost_submit(request: Request, email: str = Form("")):
        email = email.strip()
        done = page(cfg, "New token", "<h1>Check your email</h1><p class=sub>If that email is on a team, a new token is on its way.</p>")
        ip = client_ip(request)
        if not EMAIL_RE.match(email) or not limiter.allow("lost:" + ip, 5, 3600) \
                or not limiter.allow("lost-mail:" + email.lower(), 1, 600):
            return done  # same answer either way, so this can't be used to probe emails
        team = store.team_by_contact(email)
        if team and mail_enabled(cfg):
            token = store.rotate_token(team["id"])
            send_token_email(cfg, store, team["id"], token, existing=True)
        return done

    return limiter
