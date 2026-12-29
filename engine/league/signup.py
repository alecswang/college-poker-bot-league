"""Team signup on the league site: /register, /lost-token and the team-name check.

Replaces the Google Form once the server is up. Same fields as the form; team names are unique
(checked as you type and again on submit). Public signup needs a school email, and the token is only
emailed (never shown on screen), which proves the address is theirs. Others are added by hand (cli add-team).
Abuse protection without a CAPTCHA service: per-IP rate limits, a hidden honeypot field,
email/URL format checks, and a cap on how often a token can be re-sent to one address.
"""
from __future__ import annotations

import html
import json
import re
import threading
import time
from collections import defaultdict, deque
from datetime import datetime

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse

from . import layout
from .config import Config
from .mailer import mail_enabled, send_leave_notice, send_token_email
from .analytics import utm_from
from .schools import DOMAIN_NAMES
from .store import Store

EMAIL_RE = re.compile(r"^[^@\s<>,;\"']{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}$")
# School addresses: any .edu, academic second-level domains abroad (.ac.uk, .edu.au, .ac.jp, .edu.cn ...),
# and a short list of big schools whose domains follow no pattern (mostly Canada and Europe).
ACADEMIC_RE = re.compile(r"(^|\.)(edu|(ac|edu)\.[a-z]{2})$")
KNOWN_SCHOOL_DOMAINS = {
    "utoronto.ca", "ubc.ca", "mcgill.ca", "uwaterloo.ca", "mail.utoronto.ca", "queensu.ca", "ualberta.ca",
    "umontreal.ca", "uottawa.ca", "yorku.ca", "sfu.ca", "mcmaster.ca", "uwo.ca", "ucalgary.ca", "dal.ca",
    "ethz.ch", "epfl.ch", "uzh.ch", "tum.de", "lmu.de", "uni-heidelberg.de", "kth.se", "chalmers.se",
    "polytechnique.edu", "ens.fr", "uva.nl", "tudelft.nl", "ku.dk", "unimelb.edu.au", "nus.edu.sg", "ntu.edu.sg",
}


def _load_uni_domains() -> frozenset:
    # ~10,600 university domains worldwide (Hipo university-domains-list), so schools whose
    # addresses don't end in .edu / .ac.xx (most of Europe, Latin America, Japan, Hong Kong) pass too.
    from pathlib import Path
    try:
        lines = (Path(__file__).with_name("uni_domains.txt")).read_text().split()
    except OSError:
        return frozenset()
    return frozenset(l.strip().lower() for l in lines if l and not l.startswith("#") and "." in l)


UNI_DOMAINS = _load_uni_domains() | KNOWN_SCHOOL_DOMAINS


def is_school_email(addr: str, extra=()) -> bool:
    if not EMAIL_RE.match(addr or ""):
        return False
    dom = addr.rsplit("@", 1)[1].lower().rstrip(".")
    if ACADEMIC_RE.search(dom):
        return True
    extra = {d.lower().lstrip("@") for d in extra}
    parts = dom.split(".")
    # the address's domain or any parent of it (stud.uni-x.de -> uni-x.de) is a known school
    return any(".".join(parts[i:]) in UNI_DOMAINS or ".".join(parts[i:]) in extra for i in range(len(parts) - 1))


NO_SCHOOL_EMAIL = ("Please use your school email. No school email? Email league@pokerbotleague.com "
                   "with a few lines on why you want in, and we'll add you by hand.")

LINKEDIN_RE = re.compile(r"^(https?://)?([a-z]{2,3}\.)?linkedin\.com/\S+$", re.I)

def page(cfg: Config, title: str, inner: str) -> HTMLResponse:
    active = "" if title.startswith("New token") else "register"
    return layout.page(title, inner, active)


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


def validate(v: dict[str, str], cfg: Config | None = None) -> list[str]:
    errs = []
    school_only = cfg.school_email_only if cfg else False
    extra = cfg.extra_school_domains if cfg else ()
    if not 2 <= len(v["team_name"]) <= 40:
        errs.append("Team name needs 2 to 40 characters.")
    if not v["full_name"]:
        errs.append("Add your full name.")
    if not EMAIL_RE.match(v["email"]):
        errs.append("That email doesn't look right.")
    elif school_only and not is_school_email(v["email"], extra):
        errs.append(NO_SCHOOL_EMAIL)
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
        elif school_only and not is_school_email(v["teammate_email"], extra):
            errs.append("Your teammate needs to use their school email too. No school email? Email "
                        "league@pokerbotleague.com with a few lines on why you want in, and we'll add them by hand.")
        if not LINKEDIN_RE.match(v["teammate_linkedin"]):
            errs.append("Add your teammate's LinkedIn URL (linkedin.com/in/...).")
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
        SCHOOL_JSON = json.dumps(DOMAIN_NAMES)
        val = lambda k: e(v.get(k, ""))  # noqa: E731
        err = "".join(f'<div class="err">{e(x)}</div>' for x in errors)
        return f"""<span class="season">Preseason · Dec 28 – Jan 13</span><h1>Sign up your team</h1>
<p class="sub">Solo or with a friend, from any college. You'll get your upload token on the next page, and we'll email it to your school email too. No school email? Email <a href="mailto:league@pokerbotleague.com">league@pokerbotleague.com</a> and we'll get you in. First place gets a seat in the Quant Blueprint bootcamp and a custom poker set, and the top three teams get 3 months of EverythingQuant Premium.</p>
{err}<form method="post" action="/register" novalidate class="short">
<div class="trap" aria-hidden="true"><label>Website <input type="text" name="website" tabindex="-1" autocomplete="off"></label></div>
<label for="full_name">Your name</label><input type="text" id="full_name" name="full_name" maxlength="80" required value="{val('full_name')}" autocomplete="name">
<label for="email">School email <small>(we email your token here too)</small></label><input type="email" id="email" name="email" maxlength="120" required value="{val('email')}" autocomplete="email">
<div id="school_box"><label for="school">School</label><input type="text" id="school" name="school" maxlength="60" required value="{val('school')}"></div>
<p class="school-known" id="school_known" hidden>School: <b id="school_name"></b> <button type="button" class="linkbtn" id="school_change">change</button></p>
<label for="linkedin">LinkedIn URL</label><input type="url" id="linkedin" name="linkedin" maxlength="200" required value="{val('linkedin')}" placeholder="linkedin.com/in/...">
<details class="mate"{' open' if any(v.get(k) for k in ('teammate_name','teammate_email','teammate_school','teammate_linkedin')) else ''}><summary>Add a teammate <small>(optional, max 1)</small></summary>
<label for="teammate_name">Teammate name</label><input type="text" id="teammate_name" name="teammate_name" maxlength="80" value="{val('teammate_name')}">
<label for="teammate_email">Teammate school email</label><input type="email" id="teammate_email" name="teammate_email" maxlength="120" value="{val('teammate_email')}">
<label for="teammate_school">Teammate school</label><input type="text" id="teammate_school" name="teammate_school" maxlength="60" value="{val('teammate_school')}">
<label for="teammate_linkedin">Teammate LinkedIn URL</label><input type="url" id="teammate_linkedin" name="teammate_linkedin" maxlength="200" value="{val('teammate_linkedin')}" placeholder="linkedin.com/in/...">
</details>
<label for="team_name">Team name <small>(on the leaderboard)</small></label><input type="text" id="team_name" name="team_name" maxlength="40" required value="{val('team_name')}" autocomplete="off"><div class="hint" id="name_hint"></div>
<p class="go"><button class="btn main" type="submit">Sign up</button> <span class="free">Free. Takes a minute.</span></p>
</form>
<script>
{{const D={SCHOOL_JSON};
const look=v=>{{const d=(v.split('@')[1]||'').toLowerCase().trim();const k=Object.keys(D).find(x=>d===x||d.endsWith('.'+x));return k?D[k]:''}};
const em=document.getElementById('email'),sc=document.getElementById('school'),box=document.getElementById('school_box'),
known=document.getElementById('school_known'),nm=document.getElementById('school_name');let manual=false,auto='';
const show=()=>{{const n=look(em.value);if(manual){{box.hidden=false;known.hidden=true;return}}
if(n){{sc.value=auto=n;nm.textContent=n;box.hidden=true;known.hidden=false}}else{{if(sc.value===auto)sc.value='';auto='';box.hidden=false;known.hidden=true}}}};
if(sc.value&&sc.value!==look(em.value))manual=true;
em.addEventListener('input',show);show();
document.getElementById('school_change').addEventListener('click',()=>{{manual=true;show();sc.focus();sc.select()}});
const te=document.getElementById('teammate_email'),ts=document.getElementById('teammate_school');let tauto='';
te.addEventListener('input',()=>{{const n=look(te.value);if(n&&(!ts.value||ts.value===tauto))ts.value=tauto=n}});}}
</script>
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
        errors = validate(v, cfg)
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
            if str(ex) == "name_taken":
                msg = f"The team name \u201c{v['team_name']}\u201d is taken. Pick another one."
            else:
                other = str(ex).split(":", 1)[1] if ":" in str(ex) else "another team"
                msg = (f"You or your teammate are already on the team \u201c{other}\u201d. Each person can be on one team. "
                       "Lost your token? Get a new one from the upload page. Anything else, email league@pokerbotleague.com.")
            return page(cfg, "Sign up", form_html(v, [msg]))
        an = getattr(request.app.state, "analytics", None)
        if an:
            try:
                ref = request.headers.get("referer", "")
                an.record(ip, request.headers.get("user-agent", ""), "signup", "league.pokerbotleague.com",
                          "/register", "", utm_from(ref), team_id)
            except Exception:
                pass
        sent, _ = send_token_email(cfg, store, team_id, token)
        try:
            src = ""
            if an:
                src = utm_from(request.headers.get("referer", "")).get("source", "") or \
                    an.source_for(ip, request.headers.get("user-agent", ""))
            from .mailer import send_signup_notice
            send_signup_notice(cfg, store, team_id, src)
        except Exception:
            pass
        resp = page(cfg, "You're in", confirmation(v, members, sent, token))
        resp.headers["Cache-Control"] = "no-store"  # the page holds the token
        return resp

    def confirmation(v, members, sent, token):
        mate = f" and {e(members[1]['email'])}" if len(members) > 1 else ""
        box = f"""<p class="sub">Here's your upload token. It's your team's password: you paste it on the upload page.
<b>Save it now.</b> This page won't show it again.</p>
<div class="token"><code id="tok">{e(token)}</code><button class="btn" type="button" id="copytok">Copy</button></div>
<script>{{const b=document.getElementById('copytok');b.addEventListener('click',()=>{{
const t=document.getElementById('tok').textContent;
(navigator.clipboard?navigator.clipboard.writeText(t):Promise.reject()).then(()=>{{b.textContent='Copied'}},()=>{{
const r=document.createRange();r.selectNodeContents(document.getElementById('tok'));const s=getSelection();s.removeAllRanges();s.addRange(r);b.textContent='Selected, press copy'}})}})}}</script>"""
        if sent:
            inbox = f"""<p class="sub">We also emailed it to <b>{e(v['email'])}</b>{mate}, as a backup. Some school mail servers filter it, so don't count on the email.</p>"""
        else:
            inbox = f"""<p class="sub">We couldn't email it just now, so this page is your only copy. Lost it later?
<a href="/lost-token">Ask for a new token</a> with {e(v['email'])}, or email league@pokerbotleague.com.</p>"""
        return f"""<span class="season">Preseason · Dec 28 – Jan 13</span><h1>You're in, {e(v['team_name'])}</h1>
{box}
{inbox}
<p style="margin-top:22px"><a class="btn main" href="/submit">Upload your bot</a><a class="btn" href="{e(cfg.kit_url)}">Starter kit</a><a class="btn" href="{e(cfg.rules_url)}">Rules</a></p>
<p>Games run every night at 2 AM Pacific. Upload as often as you like until {e(cfg.mail.last_upload_text)}, up to {cfg.submission.max_per_day} times a day.</p>"""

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


    # ---- leaving: every team email links here (signed per team). GET only shows choices, so link
    # scanners in mail filters can't unsubscribe anyone; the buttons POST. ----
    def leave_team(t, s):
        try:
            t = int(t)
        except (TypeError, ValueError):
            return None
        team = store.team(t) if t > 0 else None
        return team if team and store.check_unsub(t, str(s or "")) else None

    bad_link = ("<h1>That link doesn't work</h1><p class=sub>Email league@pokerbotleague.com "
                "and we'll take you off.</p>")

    @app.get("/unsubscribe", response_class=HTMLResponse)
    def leave_page(t: str = "", s: str = ""):
        team = leave_team(t, s)
        if not team:
            return page(cfg, "Unsubscribe", bad_link)
        name = html.escape(team["name"])
        if team["disabled"]:
            return page(cfg, "Unsubscribe", f"<h1>{name} is withdrawn</h1><p class=sub>Your bot doesn't play and we won't email you. "
                        "Changed your mind? Email league@pokerbotleague.com.</p>")
        hidden = f'<input type="hidden" name="t" value="{int(team["id"])}"><input type="hidden" name="s" value="{html.escape(str(s))}">'
        stop = ("<p class=sub>You won't get league emails anymore.</p>" if team["email_optout"] else
                f'<form method="post" action="/unsubscribe">{hidden}<input type="hidden" name="action" value="emails">'
                '<h2>Stop league emails</h2><p>Your team stays in and your bot keeps playing. '
                'You can still ask for a new token from the upload page.</p>'
                '<p><button class="btn" type="submit">Stop emails</button></p></form>')
        return page(cfg, "Unsubscribe", f"""<h1>Leave the league, {name}?</h1>
<p class=sub>Pick one. Either way, email league@pokerbotleague.com if you change your mind.</p>
{stop}
<form method="post" action="/unsubscribe">{hidden}<input type="hidden" name="action" value="withdraw">
<h2>Withdraw {name}</h2><p>Your bot stops playing, your team comes off the leaderboard and out of the finals, and we stop emailing you.</p>
<p><button class="btn main" type="submit">Withdraw my team</button></p></form>""")

    @app.post("/unsubscribe", response_class=HTMLResponse)
    async def leave_submit(request: Request):
        form = await request.form()
        q = request.query_params
        team = leave_team(form.get("t") or q.get("t"), form.get("s") or q.get("s"))
        if not team:
            return page(cfg, "Unsubscribe", bad_link)
        action = str(form.get("action", ""))
        if form.get("List-Unsubscribe") == "One-Click":  # RFC 8058 one-click from a mail app
            action = "emails"
        name = html.escape(team["name"])
        if action == "withdraw":
            if not team["disabled"]:
                store.withdraw(team["id"])
                send_leave_notice(cfg, store, team["id"], "withdrew")
            return page(cfg, "Withdrawn", f"<h1>{name} is withdrawn</h1><p class=sub>Your bot won't play from tonight, "
                        "and we won't email you. Thanks for signing up. If you change your mind, email league@pokerbotleague.com.</p>")
        if action == "emails":
            if not team["email_optout"]:
                store.set_email_optout(team["id"])
                send_leave_notice(cfg, store, team["id"], "stopped emails")
            return page(cfg, "Unsubscribed", f"<h1>Done</h1><p class=sub>You won't get league emails anymore. {name} stays in "
                        "and your bot keeps playing.</p>")
        return page(cfg, "Unsubscribe", bad_link)


    # ---- one-time claim link (cli claim-link): GET only shows a button, so mail scanners that open
    # links can't use it up; the POST shows a new token once. ----
    @app.get("/claim", response_class=HTMLResponse)
    def claim_page(c: str = ""):
        team = store.claim_team(c)
        if not team or team["disabled"]:
            return page(cfg, "Get your token", "<h1>This link has expired or was already used</h1><p class=sub>"
                        "Email league@pokerbotleague.com and we'll send a new one.</p>")
        return page(cfg, "Get your token", f"""<h1>Get your token, {e(team['name'])}</h1>
<p class="sub">This link works once. It gives your team a new upload token and shows it on the next page.
Any older token stops working.</p>
<form method="post" action="/claim"><input type="hidden" name="c" value="{e(c)}">
<p><button class="btn main" type="submit">Show my token</button></p></form>""")

    @app.post("/claim", response_class=HTMLResponse)
    def claim_submit(c: str = Form("")):
        got = store.use_claim(c)
        if not got:
            return page(cfg, "Get your token", "<h1>This link has expired or was already used</h1><p class=sub>"
                        "Email league@pokerbotleague.com and we'll send a new one.</p>")
        team, token = got
        r = page(cfg, "Your token", f"""<h1>Here's your token, {e(team['name'])}</h1>
<p class="sub">It's your team's password: you paste it on the upload page. <b>Save it now.</b> This page won't show it again.</p>
<div class="token"><code id="tok">{e(token)}</code><button class="btn" type="button" id="copytok">Copy</button></div>
<script>{{const b=document.getElementById('copytok');b.addEventListener('click',()=>{{
const t=document.getElementById('tok').textContent;
(navigator.clipboard?navigator.clipboard.writeText(t):Promise.reject()).then(()=>{{b.textContent='Copied'}},()=>{{
const r=document.createRange();r.selectNodeContents(document.getElementById('tok'));const s=getSelection();s.removeAllRanges();s.addRange(r);b.textContent='Selected, press copy'}})}})}}</script>
<p style="margin-top:22px"><a class="btn main" href="/submit">Upload your bot</a><a class="btn" href="{e(cfg.kit_url)}">Starter kit</a></p>""")
        r.headers["Cache-Control"] = "no-store"
        return r
    return limiter
