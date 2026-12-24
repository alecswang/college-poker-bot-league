"""Small web app: register a team, upload a bot, see checks, matches and the leaderboard.

Run:  python -m league serve --port 8080
"""
from __future__ import annotations

import gzip
import hmac
import html
import io
import json
import logging
import threading
import time
import zipfile
from pathlib import Path

from fastapi import FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response

from .config import Config, load_config
from .leaderboard import compute, render_html
from .store import Store
from .submissions import SubmissionError, accept, process_pending

log = logging.getLogger("league.web")
ROOT = Path(__file__).resolve().parent.parent

PAGE = """<!doctype html><html><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>{title}</title><style>body{{font-family:system-ui,sans-serif;max-width:760px;margin:2rem auto;padding:0 1rem}}
input,button{{font:inherit;padding:.4rem;margin:.2rem 0}}label{{display:block;margin-top:.6rem}}code,pre{{background:#f4f4f4;padding:.1rem .3rem}}
pre{{padding:.6rem;overflow:auto}}nav a{{margin-right:1rem}}</style></head><body>
<nav><a href="/">Leaderboard</a><a href="/register">Sign up</a><a href="/submit">Submit a bot</a><a href="/status">My bot</a><a href="/starter.zip">Starter bot</a></nav>
{body}</body></html>"""


def page(title: str, body: str) -> HTMLResponse:
    return HTMLResponse(PAGE.format(title=html.escape(title), body=body))


def create_app(cfg: Config | None = None, run_worker: bool = True) -> FastAPI:
    cfg = cfg or load_config()
    store = Store(cfg.data)
    app = FastAPI(title="College Poker Bot League")
    wake = threading.Event()

    def worker():
        while True:
            try:
                process_pending(store, cfg)
            except Exception:
                log.exception("submission worker error")
            wake.wait(15)
            wake.clear()

    if run_worker:
        threading.Thread(target=worker, daemon=True).start()

    def team_from(token: str | None):
        if token and token.lower().startswith("bearer "):
            token = token[7:]
        team = store.team_by_token(token.strip()) if token else None
        if not team:
            raise HTTPException(401, "unknown or missing team token")
        return team

    # ---------- pages ----------
    @app.get("/", response_class=HTMLResponse)
    def index():
        return HTMLResponse(render_html(compute(store, "nightly", cfg.nightly.rank_window_nights, cfg.game.big_blind))
                            .replace("<body>", '<body><nav><a href="/register">Sign up</a> &middot; '
                                     '<a href="/submit">Submit a bot</a> &middot; <a href="/status">My bot</a> &middot; '
                                     '<a href="/starter.zip">Starter bot</a></nav>', 1))

    @app.get("/register", response_class=HTMLResponse)
    def register_page():
        if not cfg.public_registration:
            return page("Register", f"""<h1>Sign up</h1><p>Teams sign up with the <a href="{html.escape(cfg.signup_url)}">signup form</a>.
We email your team's upload token within a few minutes (or when uploads open on Dec 27).</p>""")
        code = '<label>Registration code <input name=code required></label>' if cfg.registration_code else ""
        return page("Register", f"""<h1>Register a team</h1><form method=post action="/register">
<label>Team name <input name=team_name required maxlength=40></label>
<label>School <input name=school maxlength=60></label>
<label>Contact email <input name=contact type=email maxlength=120></label>{code}
<button>Register</button></form>""")

    @app.post("/register", response_class=HTMLResponse)
    def register_form(team_name: str = Form(...), school: str = Form(""), contact: str = Form(""), code: str = Form("")):
        if not cfg.public_registration:
            raise HTTPException(404)
        try:
            _, token = _register(team_name, school, contact, code)
        except HTTPException as e:
            return page("Register", f"<p>{html.escape(e.detail)}</p><p><a href=/register>Back</a></p>")
        return page("Registered", f"""<h1>Team registered</h1><p>Your team token (save it now, it is shown only once):</p>
<pre>{html.escape(token)}</pre><p>Next: download the <a href=/starter.zip>starter bot</a>, then <a href=/submit>submit</a>.</p>""")

    @app.get("/submit", response_class=HTMLResponse)
    def submit_page():
        return page("Submit", """<h1>Submit a bot</h1><p>Zip a folder with <code>bot.py</code> at the top.
Every upload is smoke-tested against house bots before it can play.</p>
<form method=post action="/submit" enctype="multipart/form-data">
<label>Team token <input name=token required size=40></label>
<label>Bot zip <input type=file name=file accept=".zip" required></label><button>Upload</button></form>""")

    @app.post("/submit", response_class=HTMLResponse)
    async def submit_form(token: str = Form(...), file: UploadFile = File(...)):
        try:
            team = team_from(token)
            sub_id = _submit(team["id"], await file.read(cfg.submission.max_zip_bytes + 1))
        except (HTTPException, SubmissionError) as e:
            return page("Submit", f"<p>Upload refused: {html.escape(getattr(e, 'detail', str(e)))}</p><p><a href=/submit>Back</a></p>")
        return page("Submitted", f"<p>Submission #{sub_id} received and queued for its smoke test. "
                                 f"Check <a href=/status>My bot</a> in a minute.</p>")

    @app.get("/status", response_class=HTMLResponse)
    def status_page(token: str = ""):
        if not token:
            return page("My bot", """<h1>My bot</h1><form><label>Team token <input name=token size=40></label>
<button>Show</button></form>""")
        team = team_from(token)
        subs = store.submissions_for(team["id"])
        items = []
        for s in subs[:10]:
            rep = json.loads(s["report"] or "{}")
            detail = ", ".join(rep.get("problems") or ([rep["error"]] if rep.get("error") else []))
            tail = html.escape(rep.get("stderr_tail", "")[-1500:])
            items.append(f"<li>#{s['id']} &middot; {time.strftime('%b %d %H:%M', time.gmtime(s['created_at']))} UTC "
                         f"&middot; <b>{s['status']}</b> {html.escape(detail)}"
                         + (f"<details><summary>stderr</summary><pre>{tail}</pre></details>" if tail else "") + "</li>")
        matches = store.matches_for_team(team["id"], 20)
        mrows = "".join(
            f"<li>{m['label']} match {m['id']}: {m['chips'] / max(m['hands'], 1) / cfg.game.big_blind * 1000:+.0f} mbb/hand"
            f" over {m['hands']} hands{(' &middot; benched: ' + html.escape(m['benched'])) if m['benched'] else ''}"
            f" &middot; <a href='/api/me/matches/{m['id']}/hands?token={html.escape(token)}'>hands</a>"
            f" &middot; <a href='/api/me/matches/{m['id']}/stderr?token={html.escape(token)}'>stderr</a></li>"
            for m in matches)
        return page("My bot", f"<h1>{html.escape(team['name'])}</h1><h2>Submissions</h2><ul>{''.join(items) or '<li>none yet</li>'}</ul>"
                              f"<h2>Recent matches</h2><ul>{mrows or '<li>none yet</li>'}</ul>")

    @app.get("/starter.zip")
    def starter_zip():
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for p in (ROOT / "sdk" / "starter_bot").glob("*.py"):
                z.write(p, f"starter_bot/{p.name}")
        return Response(buf.getvalue(), media_type="application/zip",
                        headers={"Content-Disposition": "attachment; filename=starter_bot.zip"})

    # ---------- JSON API ----------
    def _register(team_name, school, contact, code):
        team_name = team_name.strip()
        if not (2 <= len(team_name) <= 40):
            raise HTTPException(400, "team name must be 2-40 characters")
        if cfg.registration_code and code != cfg.registration_code:
            raise HTTPException(403, "wrong registration code")
        try:
            return store.create_team(team_name, school.strip()[:60], contact.strip()[:120])
        except Exception:
            raise HTTPException(409, "that team name is taken")

    def _submit(team_id: int, data: bytes) -> int:
        sub_id = accept(store, cfg, team_id, data)
        wake.set()
        return sub_id

    @app.post("/api/register")
    async def api_register(req: Request):
        if not cfg.public_registration:
            raise HTTPException(404, "registration is through the signup form")
        body = await req.json()
        team_id, token = _register(body.get("team_name", ""), body.get("school", ""),
                                   body.get("contact", ""), body.get("code", ""))
        return {"team_id": team_id, "token": token}

    @app.post("/api/submit")
    async def api_submit(file: UploadFile = File(...), authorization: str | None = Header(None)):
        team = team_from(authorization)
        try:
            sub_id = _submit(team["id"], await file.read(cfg.submission.max_zip_bytes + 1))
        except SubmissionError as e:
            raise HTTPException(400, str(e))
        return {"submission_id": sub_id, "status": "pending"}

    @app.get("/api/me/submissions")
    def api_subs(authorization: str | None = Header(None)):
        team = team_from(authorization)
        return [{"id": s["id"], "created_at": s["created_at"], "status": s["status"],
                 "report": json.loads(s["report"] or "{}")} for s in store.submissions_for(team["id"])]

    def _own_match(team, match_id: int):
        for m in store.matches_for_team(team["id"], 10_000):
            if m["id"] == match_id:
                return m
        raise HTTPException(404, "no such match for your team")

    @app.get("/api/me/matches/{match_id}/hands")
    def api_hands(match_id: int, token: str = "", authorization: str | None = Header(None)):
        team = team_from(authorization or token)
        m = _own_match(team, match_id)
        p = Path(m["log_dir"]) / f"view_{m['seat_slot']}.jsonl.gz"
        if not p.exists():
            raise HTTPException(404, "log not available")
        return PlainTextResponse(gzip.decompress(p.read_bytes()).decode())

    @app.get("/api/me/matches/{match_id}/stderr")
    def api_stderr(match_id: int, token: str = "", authorization: str | None = Header(None)):
        team = team_from(authorization or token)
        m = _own_match(team, match_id)
        p = Path(m["log_dir"]) / f"stderr_{m['seat_slot']}.txt"
        return PlainTextResponse(p.read_text() if p.exists() else "")

    @app.get("/api/leaderboard")
    def api_leaderboard(label: str = "nightly"):
        return JSONResponse(compute(store, label, cfg.nightly.rank_window_nights, cfg.game.big_blind))

    # ---------- admin API (used by the signup form's Apps Script) ----------
    def require_admin(key: str | None):
        if not cfg.admin_token:
            raise HTTPException(404)
        if not key or not hmac.compare_digest(key.encode(), cfg.admin_token.encode()):
            raise HTTPException(401, "bad admin key")

    @app.post("/api/admin/teams")
    async def admin_upsert_team(req: Request, x_admin_key: str | None = Header(None)):
        """Create a team from one signup (or re-issue its token). Body: response_id, team_name,
        school, email, name, and optional teammate_name / teammate_email / teammate_school."""
        require_admin(x_admin_key)
        b = await req.json()
        email = str(b.get("email", "")).strip()
        team_name = str(b.get("team_name", "")).strip()
        if not email or not team_name:
            raise HTTPException(400, "team_name and email are required")
        members = [{"name": str(b.get("name", ""))[:80], "email": email[:120], "school": str(b.get("school", ""))[:60]}]
        if b.get("teammate_email") or b.get("teammate_name"):
            members.append({"name": str(b.get("teammate_name", ""))[:80], "email": str(b.get("teammate_email", ""))[:120],
                            "school": str(b.get("teammate_school", ""))[:60]})
        schools = sorted({m["school"].strip() for m in members if m["school"].strip()})
        res = store.upsert_team_from_signup(str(b.get("response_id", ""))[:100], team_name, " / ".join(schools),
                                            email, members)
        log.info("admin: team %s %s (%s)", res["team_id"], "re-issued" if res["existing"] else "created", res["team_name"])
        return res

    @app.post("/api/admin/teams/{team_id}/token")
    def admin_rotate(team_id: int, x_admin_key: str | None = Header(None)):
        require_admin(x_admin_key)
        team = store.team(team_id)
        if not team:
            raise HTTPException(404, "no such team")
        return {"team_id": team_id, "team_name": team["name"], "token": store.rotate_token(team_id)}

    @app.get("/api/admin/teams")
    def admin_list(x_admin_key: str | None = Header(None)):
        require_admin(x_admin_key)
        out = []
        for t in store.teams():
            subs = store.submissions_for(t["id"])
            out.append({"team_id": t["id"], "team_name": t["name"], "school": t["school"], "contact": t["contact"],
                        "submissions": len(subs), "active": any(s["status"] == "active" for s in subs)})
        return out

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    return app
