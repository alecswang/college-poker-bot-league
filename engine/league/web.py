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
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response

from . import layout
from .config import Config, load_config
from .leaderboard import (compute, compute_night, compute_schools, nights_list_html, render_body, render_night_body,
                          render_schools_body, render_team_body, team_history, team_path, find_team,
                          team_versions)
from .store import Store
from .mailer import send_token_email
from .submissions import SubmissionError, accept, process_pending

log = logging.getLogger("league.web")
ROOT = Path(__file__).resolve().parent.parent

def page(title: str, body: str, active: str = "", wide: bool = False) -> HTMLResponse:
    return layout.page(title, body, active, wide)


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

    from .signup import install as install_signup
    install_signup(app, cfg, store)

    # ---------- scrims on demand (League Bot's /scrim), for the bot only ----------
    from .scrim import Scrims, ensure_key
    scrims = Scrims(store, cfg)
    try:
        scrim_key = ensure_key(cfg)
    except Exception:
        log.exception("scrim key unavailable; scrims are off")
        scrim_key = ""

    def scrim_auth(key: str | None):
        if not scrim_key or not key or not hmac.compare_digest(key.encode(), scrim_key.encode()):
            raise HTTPException(404)

    @app.post("/api/scrim")
    async def scrim_new(req: Request, x_scrim_key: str | None = Header(None)):
        scrim_auth(x_scrim_key)
        b = await req.json()
        job, err = scrims.submit(str(b.get("team", ""))[:80], str(b.get("opponent", ""))[:80], str(b.get("by", "")))
        if err:
            return JSONResponse({"error": err}, status_code=400)
        return JSONResponse(job)

    @app.get("/api/scrim/{jid}")
    def scrim_get(jid: str, x_scrim_key: str | None = Header(None)):
        scrim_auth(x_scrim_key)
        job = scrims.get(jid)
        if not job:
            raise HTTPException(404)
        return JSONResponse(job)

    def team_from(token: str | None):
        if token and token.lower().startswith("bearer "):
            token = token[7:]
        team = store.team_by_token(token.strip()) if token else None
        if not team:
            raise HTTPException(401, "unknown or missing team token")
        return team

    # ---------- pages ----------
    @app.get("/", response_class=HTMLResponse)
    def index(night: int | None = None):
        if night is not None:          # one past night, on the same leaderboard page
            one = compute_night(store, night, cfg.game.big_blind)
            if not one:
                raise HTTPException(404)
            return page(f"Night {night}", render_night_body(one) + nights_list_html(store, cfg.data, current=night),
                        "leaderboard", wide=True)
        board = compute(store, "nightly", cfg.nightly.board_window_nights, cfg.game.big_blind)
        return page("Leaderboard", render_body(board) + nights_list_html(store, cfg.data), "leaderboard", wide=True)

    def _team_or_404(team_ref: str):
        team, moved = find_team(store, team_ref)
        if not team or team["disabled"]:
            raise HTTPException(404)
        return team, moved

    def _shown(history, night):
        if not history:
            return None
        if night is not None:
            return next((h for h in history if h["night"] == night), None) or history[-1]
        return history[-1]

    @app.get("/schools", response_class=HTMLResponse)
    def schools_page():
        board = compute(store, "nightly", cfg.nightly.board_window_nights, cfg.game.big_blind)
        return page("School vs school", render_schools_body(compute_schools(store, board), board), "leaderboard", wide=True)

    @app.get("/team/{team_ref}", response_class=HTMLResponse)
    def team_page(team_ref: str, night: int | None = None):
        team, moved = _team_or_404(team_ref)
        if moved:
            return RedirectResponse(moved + (f"?night={int(night)}" if night is not None else ""), status_code=301)
        history = team_history(store, team["id"], "nightly", cfg.game.big_blind, cfg.nightly.board_window_nights)
        board = compute(store, "nightly", cfg.nightly.board_window_nights, cfg.game.big_blind)
        row = next((r for r in board["rows"] if r["team_id"] == team["id"]), None)
        ranked = sum(1 for r in board["rows"] if r.get("rank"))
        shown = _shown(history, night)
        path = team_path(team["id"], team["name"])
        head = ""
        if shown:
            e = html.escape
            q = f"?night={shown['night']}"
            what = (f"#{shown['rank']} of {shown['of']}" if shown["rank"] else "exhibition")
            title = f"{team['name']}: {what} after Night {shown['night']} · College Poker Bot League"
            desc = (f"{team['name']}{' (' + team['school'] + ')' if team['school'] else ''} is {what} after Night "
                    f"{shown['night']}, {shown['mbb']:+.1f} mbb/hand. Student-built poker bots play each other every night.")
            img = f"{cfg.public_url}{path}/card.jpg{q}&v=3"
            alt = f"{team['name']} result card: {what} after Night {shown['night']}"
            head = (f'<meta property="og:type" content="website"><meta property="og:site_name" content="College Poker Bot League">'
                    f'<meta property="og:title" content="{e(title)}"><meta property="og:description" content="{e(desc)}">'
                    f'<meta property="og:url" content="{e(cfg.public_url + path + q)}"><meta property="og:image" content="{e(img)}">'
                    f'<meta property="og:image:width" content="1200"><meta property="og:image:height" content="630">'
                    f'<meta property="og:image:alt" content="{e(alt)}">'
                    f'<meta name="twitter:card" content="summary_large_image"><meta name="twitter:title" content="{e(title)}">'
                    f'<meta name="twitter:description" content="{e(desc)}"><meta name="twitter:image" content="{e(img)}">'
                    f'<meta name="twitter:image:alt" content="{e(alt)}"><meta name="description" content="{e(desc)}">'
                    f'<link rel="canonical" href="{e(cfg.public_url + path + q)}">')
        schools = compute_schools(store, board)
        mine = next((x for x in schools if team["id"] in x["team_ids"]), None)
        school_line = (f"{mine['school']}: #{mine['rank']} of {len(schools)} schools" if mine else "")
        body = render_team_body(team, row, ranked, history, shown, cfg.public_url, school_line,
                                versions=team_versions(store, team["id"]))
        return layout.page(team["name"], body, "leaderboard", head=head)

    def _card(team_ref: str, night: int | None, fmt: str):
        from .cards import card_jpg, card_png, card_webp
        team, _ = _team_or_404(team_ref)
        shown = _shown(team_history(store, team["id"], "nightly", cfg.game.big_blind, cfg.nightly.board_window_nights), night)
        if not shown:
            raise HTTPException(404)
        kw = dict(team=team["name"], school=team["school"] or "", night=shown["night"], rank=shown["rank"],
                  of=shown["of"], mbb=shown["mbb"], when=shown["started_at"])
        make, kind = {"jpg": (card_jpg, "image/jpeg"), "webp": (card_webp, "image/webp"), "png": (card_png, "image/png")}[fmt]
        body = make(**kw)
        age = 86400 if night is not None else 3600   # a given night's card never changes
        return Response(body, media_type=kind, headers={"Cache-Control": f"public, max-age={age}"})

    @app.get("/team/{team_ref}/card.png")
    def team_card(team_ref: str, night: int | None = None):
        return _card(team_ref, night, "png")

    @app.get("/team/{team_ref}/card.jpg")
    def team_card_jpg(team_ref: str, night: int | None = None):
        return _card(team_ref, night, "jpg")

    @app.get("/team/{team_ref}/card.webp")
    def team_card_webp(team_ref: str, night: int | None = None):
        return _card(team_ref, night, "webp")

    def submit_form_html(msg: str = "") -> str:
        return f"""<h1>Upload your bot</h1>
<p class="sub">Zip a folder with <code>bot.py</code> at the top. Each upload is smoke-tested against house bots
before it can play, and your newest bot that passes plays in the next nightly run.</p>{msg}
<form method="post" action="/submit" enctype="multipart/form-data">
<label for="token">Team token <small>(from your signup email)</small></label>
<input type="password" id="token" name="token" required autocomplete="off">
<label for="file">Bot zip</label><input type="file" id="file" name="file" accept=".zip" required>
<p style="margin-top:18px"><button class="btn main" type="submit">Upload</button>
<a class="btn" href="/starter.zip">Download the starter bot</a></p></form>
<p class="soft">No token yet? <a href="/register">Sign up</a>. Lost it? <a href="/lost-token">Get a new one</a>.</p>"""

    @app.get("/submit", response_class=HTMLResponse)
    def submit_page():
        return page("Upload", submit_form_html(), "submit")

    @app.post("/submit", response_class=HTMLResponse)
    async def submit_form(token: str = Form(...), file: UploadFile = File(...)):
        try:
            team = team_from(token)
            sub_id = _submit(team["id"], await file.read(cfg.submission.max_zip_bytes + 1))
        except (HTTPException, SubmissionError) as e:
            msg = f'<div class="err">Upload refused: {html.escape(str(getattr(e, "detail", e)))}</div>'
            return page("Upload", submit_form_html(msg), "submit")
        return page("Uploaded", f"""<h1>Upload received</h1>
<p class="sub">Submission #{sub_id} for {html.escape(team['name'])} is queued for its smoke test, which takes about a minute.</p>
<a class="btn main" href="/status">See it in My bot</a><a class="btn" href="/submit">Upload another</a>""", "submit")

    @app.get("/status", response_class=HTMLResponse)
    def status_page(token: str = ""):
        form = """<form method="get" action="/status"><label for="token">Team token <small>(from your signup email)</small></label>
<input type="password" id="token" name="token" required autocomplete="off">
<p style="margin-top:18px"><button class="btn main" type="submit">Show my bot</button></p></form>
<p class="soft">No token yet? <a href="/register">Sign up</a>. Lost it? <a href="/lost-token">Get a new one</a>.</p>"""
        if not token:
            return page("My bot", '<h1>My bot</h1><p class="sub">Your uploads, smoke-test results, match results and '
                                  'error logs. Only your team can see them.</p>' + form, "status")
        try:
            team = team_from(token)
        except HTTPException:
            return layout.page("My bot", '<h1>My bot</h1><div class="err">That token doesn\'t match a team.</div>' + form,
                               "status", status_code=401)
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
        tq = html.escape(token)
        mrows = "".join(
            f"<li>{m['label']} match {m['id']}: {m['chips'] / max(m['hands'], 1) / cfg.game.big_blind * 1000:+.0f} mbb/hand"
            f" over {m['hands']} hands{(' &middot; benched: ' + html.escape(m['benched'])) if m['benched'] else ''}"
            f" &middot; <a href='/api/me/matches/{m['id']}/hands?token={tq}'>hands</a>"
            f" &middot; <a href='/api/me/matches/{m['id']}/stderr?token={tq}'>stderr</a></li>"
            for m in matches)
        return page("My bot", f"""<h1>{html.escape(team['name'])}</h1>
<p class="sub">Only your team can see this page. <a href="/submit">Upload a new bot</a>.</p>
<h2>Uploads</h2><ul class="list">{''.join(items) or '<li>None yet.</li>'}</ul>
<h2>Recent matches</h2><ul class="list">{mrows or '<li>None yet. Nightly games run at 2 AM Pacific.</li>'}</ul>""", "status")

    @app.get("/starter.zip")
    def starter_zip():
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for p in (ROOT / "sdk" / "starter_bot").glob("*.py"):
                z.write(p, f"starter_bot/{p.name}")
        return Response(buf.getvalue(), media_type="application/zip",
                        headers={"Content-Disposition": "attachment; filename=starter_bot.zip"})

    # ---------- JSON API ----------
    def _submit(team_id: int, data: bytes) -> int:
        sub_id = accept(store, cfg, team_id, data)
        wake.set()
        return sub_id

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

    @app.get("/api/school-board")
    def api_school_board():
        """School vs school board as JSON (same numbers as /schools), for the Discord bot. No personal data."""
        board = compute(store, "nightly", cfg.nightly.board_window_nights, cfg.game.big_blind)
        rows = [{"rank": s["rank"], "school": s["school"], "score": s["score"], "teams": s["teams"],
                 "best_team": s["best"]["team"]} for s in compute_schools(store, board)]
        return JSONResponse({"schools": rows, "last_night": board.get("last_night")},
                            headers={"Cache-Control": "public, max-age=300"})

    @app.get("/api/schools")
    def api_schools(request: Request):
        """School names with at least one team, for the site's "Teams from" row. No personal data."""
        from .schools import schools
        origin = request.headers.get("origin", "")
        headers = {"Cache-Control": "public, max-age=300"}
        if origin in ("https://pokerbotleague.com", "https://www.pokerbotleague.com"):
            headers["Access-Control-Allow-Origin"] = origin
        return JSONResponse({"schools": schools(store)}, headers=headers)

    @app.post("/hooks/brevo")
    async def brevo_hook(req: Request):
        """Brevo transactional webhook. An unsubscribe (Gmail's header button goes to Brevo) or a spam
        complaint puts the team on the league opt-out list, but only when the event names a Message-ID
        that we sent to that address, so a forged request can't unsubscribe anyone."""
        from .mailer import send_leave_notice
        try:
            body = await req.json()
        except Exception:
            return JSONResponse({"ok": True})
        events = body if isinstance(body, list) else [body]
        for ev in events[:50]:
            if not isinstance(ev, dict):
                continue
            kind = str(ev.get("event", "")).lower()
            if kind not in ("unsubscribed", "unsubscribe", "spam", "complaint"):
                continue
            row = store.email_by_msg_id(str(ev.get("email", "")), str(ev.get("message-id") or ev.get("message_id") or ""))
            if not row or not row["team_id"]:
                log.info("brevo %s event with no matching sent email; ignored", kind)
                continue
            team = store.team(row["team_id"])
            if team and not team["email_optout"]:
                store.set_email_optout(team["id"])
                what = "marked a league email as spam" if kind in ("spam", "complaint") else "stopped emails"
                send_leave_notice(cfg, store, team["id"], what, "Gmail's unsubscribe button (through Brevo)")
                log.info("team %s opted out via brevo %s event", team["id"], kind)
        return JSONResponse({"ok": True})

    @app.get("/api/night/{night_id}/highlights")
    def api_highlights(night_id: int):
        from .highlights import night_highlights
        h = night_highlights(store, cfg.data, night_id, cfg.game.big_blind)
        if not h:
            raise HTTPException(404)
        return JSONResponse(h, headers={"Cache-Control": "public, max-age=600"})

    @app.get("/hand/{night_id}/{table}/{hand_no}", response_class=HTMLResponse)
    def hand_page(night_id: int, table: str, hand_no: int):
        from .highlights import find_hand, render_hand_body
        h, seats = find_hand(store, night_id, table, hand_no)
        if not h:
            raise HTTPException(404)
        return page(f"Night {night_id} hand {hand_no} · College Poker Bot League",
                    render_hand_body(night_id, table, h, seats, cfg.game.big_blind, cfg.game.starting_stack), wide=True)

    @app.get("/api/school-tags")
    def api_school_tags():
        """Tidy school names (one per school with an active team) for the Discord school-tag picker."""
        from .leaderboard import school_tags
        return JSONResponse({"schools": school_tags(store)}, headers={"Cache-Control": "public, max-age=300"})

    @app.get("/logs/{fname}")
    def logs_file(fname: str):
        from fastapi.responses import FileResponse
        from .publiclogs import LOG_NAME
        if not LOG_NAME.match(fname):
            raise HTTPException(404)
        p = cfg.data / "public" / "logs" / fname
        if not p.is_file():
            raise HTTPException(404)
        return FileResponse(p, media_type="application/zip", filename=fname)

    @app.get("/api/leaderboard")
    def api_leaderboard(label: str = "nightly"):
        return JSONResponse(compute(store, label, cfg.nightly.board_window_nights, cfg.game.big_blind))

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
    def admin_rotate(team_id: int, email: bool = False, x_admin_key: str | None = Header(None)):
        require_admin(x_admin_key)
        team = store.team(team_id)
        if not team:
            raise HTTPException(404, "no such team")
        token = store.rotate_token(team_id)
        sent = send_token_email(cfg, store, team_id, token, existing=True)[0] if email else False
        return {"team_id": team_id, "team_name": team["name"], "token": token, "emailed": sent}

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

    from .analytics import install as install_analytics
    from .signup import client_ip
    install_analytics(app, store, cfg, lambda t, b: page(t, b), client_ip, require_admin)

    return app
