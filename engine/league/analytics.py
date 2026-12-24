"""Cookieless visit and signup counting for pokerbotleague.com and this server.

What is counted
  * page views: the static site sends a beacon to POST /api/hit; league pages are counted here
  * a daily visitor id: sha256(daily random salt + IP + user agent). The salt lives only in memory
    and changes every UTC day, so ids can't be linked across days or turned back into an IP.
    No cookies, no localStorage, no IP addresses stored.
  * where visits came from: utm_source / utm_medium / utm_campaign, else the referring site
  * the funnel: visit -> saw the signup page -> signed up -> uploaded a bot

Read it at /stats (admin key) or with `python -m league stats`.
"""
from __future__ import annotations

import calendar
import hashlib
import hmac
import html
import json
import re
import secrets
import threading
import time
from collections import Counter, defaultdict
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, Response

SCHEMA = """
CREATE TABLE IF NOT EXISTS hits (
  id INTEGER PRIMARY KEY, at REAL NOT NULL, day TEXT NOT NULL, visitor TEXT NOT NULL,
  event TEXT NOT NULL,            -- view | signup
  host TEXT DEFAULT '', path TEXT DEFAULT '', ref TEXT DEFAULT '',
  src TEXT DEFAULT '', med TEXT DEFAULT '', camp TEXT DEFAULT '', team_id INTEGER
);
CREATE INDEX IF NOT EXISTS hits_day ON hits(day);
"""

OWN_HOSTS = ("pokerbotleague.com", "www.pokerbotleague.com", "league.pokerbotleague.com",
             "alecswang.github.io")
BOT_RE = re.compile(r"bot|crawl|spider|slurp|preview|facebookexternalhit|headless|curl|wget|python-|"
                    r"httpclient|go-http|okhttp|monitor|uptime|lighthouse|scanner", re.I)
LEAGUE_PAGES = {"/": "/leaderboard", "/register": "/register", "/submit": "/submit",
                "/status": "/status", "/lost-token": "/lost-token"}
FUNNEL_STEPS = ("Visited", "Saw signup page", "Signed up", "Uploaded a bot")


def _clean(s, n=120) -> str:
    return re.sub(r"[\x00-\x1f]", "", str(s or ""))[:n].strip()


def _host(url: str) -> str:
    try:
        h = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    return h[4:] if h.startswith("www.") and h != "www.pokerbotleague.com" else h


def utm_from(url: str) -> dict:
    try:
        q = parse_qs(urlsplit(url).query)
    except ValueError:
        return {}
    return {k: _clean(q[f"utm_{k}"][0].lower(), 60) for k in ("source", "medium", "campaign")
            if q.get(f"utm_{k}")}


class Analytics:
    def __init__(self, store):
        self.store = store
        self._salt_day, self._salt = "", b""
        self._lock = threading.Lock()
        self._recent = defaultdict(list)   # visitor -> recent hit times, to cap floods
        with store.conn() as c:
            c.executescript(SCHEMA)

    # ---------- recording ----------
    def visitor(self, ip: str, ua: str) -> tuple[str, str]:
        day = time.strftime("%Y-%m-%d", time.gmtime())
        with self._lock:
            if day != self._salt_day:
                self._salt_day, self._salt = day, secrets.token_bytes(16)
                self._recent.clear()
            vid = hashlib.sha256(self._salt + ip.encode() + b"|" + ua.encode()).hexdigest()[:16]
        return day, vid

    def record(self, ip: str, ua: str, event: str, host: str = "", path: str = "", ref: str = "",
               utm: dict | None = None, team_id: int | None = None) -> bool:
        if event == "view" and (not ua or BOT_RE.search(ua)):
            return False
        day, vid = self.visitor(ip, ua)
        now = time.time()
        with self._lock:
            times = [t for t in self._recent[vid] if now - t < 60]
            if event == "view" and len(times) >= 30:
                return False
            times.append(now)
            self._recent[vid] = times
        ref_host = _host(ref)
        if ref_host in OWN_HOSTS:
            ref_host = ""
        utm = utm or {}
        with self.store.conn() as c:
            c.execute("INSERT INTO hits(at,day,visitor,event,host,path,ref,src,med,camp,team_id) "
                      "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                      (now, day, vid, event, _clean(host, 60), _clean(path, 200), ref_host,
                       utm.get("source", ""), utm.get("medium", ""), utm.get("campaign", ""), team_id))
        return True

    def source_for(self, ip: str, ua: str) -> str:
        """Where this visitor came from today: first utm source, else first outside referrer."""
        day, vid = self.visitor(ip, ua)
        with self.store.conn() as c:
            for src, ref in c.execute("SELECT src, ref FROM hits WHERE day=? AND visitor=? ORDER BY at", (day, vid)):
                if src:
                    return src
                if ref:
                    return ref
        return ""

    # ---------- reading ----------
    def summary(self, days: int = 30) -> dict:
        since = time.strftime("%Y-%m-%d", time.gmtime(time.time() - (days - 1) * 86400))
        since_ts = calendar.timegm(time.strptime(since, "%Y-%m-%d"))
        with self.store.conn() as c:
            rows = [dict(r) for r in c.execute(
                "SELECT day,visitor,event,host,path,ref,src,med,camp,team_id,at FROM hits "
                "WHERE day >= ? ORDER BY at", (since,))]
            subs = {r[0]: r[1] for r in c.execute(
                "SELECT team_id, MIN(created_at) FROM submissions GROUP BY team_id")}
            teams = {r[0]: r[1] for r in c.execute("SELECT id, name FROM teams")}

        # where each visitor-day came from: first utm source, else first outside referrer
        origin = {}
        for r in rows:
            k = (r["day"], r["visitor"])
            label = r["src"] or r["ref"]
            if k not in origin or (origin[k] == "direct" and label):
                origin[k] = label or "direct"
        per_day = defaultdict(lambda: {"views": 0, "visitors": set(), "signups": 0, "uploads": 0})
        funnel = defaultdict(lambda: [set(), set(), set(), set()])
        pages, refs, camps = Counter(), Counter(), Counter()
        signups = []
        for r in rows:
            k = (r["day"], r["visitor"])
            src = origin[k]
            d = per_day[r["day"]]
            if r["event"] == "view":
                d["views"] += 1
                d["visitors"].add(r["visitor"])
                funnel[src][0].add(k)
                path = r["path"]
                pages[(r["host"].replace("league.pokerbotleague.com", "league") or "?") + " " + path] += 1
                if path.startswith("/register"):
                    funnel[src][1].add(k)
                if r["ref"]:
                    refs[r["ref"]] += 1
                if r["camp"]:
                    camps[f"{r['src']} / {r['camp']}"] += 1
            elif r["event"] == "signup":
                d["signups"] += 1
                funnel[src][0].add(k)
                funnel[src][1].add(k)
                funnel[src][2].add(r["team_id"])
                signups.append((r["team_id"], src, r["at"]))
                if r["team_id"] in subs:
                    funnel[src][3].add(r["team_id"])
        for tid, first in subs.items():
            if first >= since_ts:
                per_day[time.strftime("%Y-%m-%d", time.gmtime(first))]["uploads"] += 1
        return {
            "days": days,
            "per_day": [{"day": day, "views": v["views"], "visitors": len(v["visitors"]),
                         "signups": v["signups"], "uploads": v["uploads"]}
                        for day, v in sorted(per_day.items())],
            "funnel": sorted(([s] + [len(x) for x in steps] for s, steps in funnel.items()),
                             key=lambda f: (-f[3], -f[1])),
            "pages": pages.most_common(15), "referrers": refs.most_common(15),
            "campaigns": camps.most_common(15),
            "signups": [{"team": teams.get(t, f"#{t}"), "source": s,
                         "at": time.strftime("%b %d %H:%M UTC", time.gmtime(a)),
                         "uploaded": t in subs} for t, s, a in reversed(signups)][:30],
        }


def install(app: FastAPI, store, cfg, page, client_ip, require_admin) -> Analytics:
    an = Analytics(store)
    app.state.analytics = an
    origins = {"https://pokerbotleague.com", "https://www.pokerbotleague.com"}

    @app.middleware("http")
    async def count_league_pages(request: Request, call_next):
        resp = await call_next(request)
        try:
            path = request.url.path
            if request.method == "GET" and path in LEAGUE_PAGES and resp.status_code == 200 \
                    and not (path == "/status" and request.query_params.get("token")):
                an.record(client_ip(request), request.headers.get("user-agent", ""), "view",
                          "league.pokerbotleague.com", LEAGUE_PAGES[path],
                          request.headers.get("referer", ""), utm_from(str(request.url)))
        except Exception:
            pass
        return resp

    @app.post("/api/hit")
    async def hit(request: Request):
        """Beacon from the static site: text/plain JSON {h, p, r, q} (host, path, referrer, query)."""
        headers = {"Access-Control-Allow-Origin": request.headers.get("origin", "")} \
            if request.headers.get("origin") in origins else {}
        try:
            body = json.loads((await request.body())[:2000] or b"{}")
            host = _clean(body.get("h"), 60).lower()
            if host in OWN_HOSTS:
                an.record(client_ip(request), request.headers.get("user-agent", ""), "view", host,
                          _clean(body.get("p"), 200) or "/", _clean(body.get("r"), 300),
                          utm_from("?" + _clean(body.get("q"), 400).lstrip("?")))
        except Exception:
            pass
        return Response(status_code=204, headers=headers)

    def stats_html(s: dict) -> str:
        e = html.escape
        tot_v = sum(d["visitors"] for d in s["per_day"])
        tot_p = sum(d["views"] for d in s["per_day"])
        tot_s = sum(d["signups"] for d in s["per_day"])
        tot_u = sum(d["uploads"] for d in s["per_day"])

        def table(head, rows):
            return ("<table class='st'><tr>" + "".join(f"<th>{e(h)}</th>" for h in head) + "</tr>"
                    + ("".join("<tr>" + "".join(f"<td>{e(str(c))}</td>" for c in r) + "</tr>" for r in rows)
                       or f"<tr><td colspan={len(head)}>Nothing yet.</td></tr>") + "</table>")

        def pct(a, b):
            return f"{a} ({a / b:.0%})" if b else str(a)
        funnel_rows = [[f[0], f[1], pct(f[2], f[1]), pct(f[3], f[1]), pct(f[4], f[3])] for f in s["funnel"]]
        rng = " · ".join(f"<a href='?days={d}'>{d} days</a>" if d != s["days"] else f"<b>{d} days</b>"
                         for d in (1, 7, 30, 90))
        return f"""<style>.st{{border-collapse:collapse;width:100%;margin:6px 0 26px;font-size:15px}}
.st th,.st td{{text-align:left;padding:6px 10px;border-bottom:1px solid #e2e6e3}}.st th{{font-weight:700}}
.nums{{display:flex;gap:28px;flex-wrap:wrap;margin:10px 0 24px}}.nums b{{display:block;font-size:30px}}</style>
<h1>Traffic</h1><p class="sub">{rng}. Visitors are counted once per day. No cookies.</p>
<div class="nums"><div><b>{tot_v}</b>visitors</div><div><b>{tot_p}</b>page views</div>
<div><b>{tot_s}</b>signups</div><div><b>{tot_u}</b>first uploads</div></div>
<h2>Funnel by source</h2>{table(["Source", "Visited", "Saw signup page", "Signed up", "Uploaded a bot"], funnel_rows)}
<h2>Recent signups</h2>{table(["Team", "Source", "When", "Uploaded"],
                                  [[x["team"], x["source"], x["at"], "yes" if x["uploaded"] else "not yet"]
                                   for x in s["signups"]])}
<h2>By day</h2>{table(["Day (UTC)", "Visitors", "Views", "Signups", "First uploads"],
                         [[d["day"], d["visitors"], d["views"], d["signups"], d["uploads"]]
                          for d in reversed(s["per_day"])])}
<h2>Referring sites</h2>{table(["Site", "Views"], s["referrers"])}
<h2>Campaigns</h2>{table(["Source / campaign", "Views"], s["campaigns"])}
<h2>Top pages</h2>{table(["Page", "Views"], s["pages"])}"""

    login = """<h1>Traffic</h1><form method="post" action="/stats"><label for="key">Admin key</label>
<input type="password" id="key" name="key" required autocomplete="current-password">
<input type="hidden" name="days" value="{days}">
<p style="margin-top:18px"><button class="btn main" type="submit">Show traffic</button></p></form>"""

    def stats_page(key: str, days: int):
        days = max(1, min(int(days or 30), 365))
        if not key:
            return page("Traffic", login.format(days=days))
        try:
            require_admin(key)
        except Exception:
            return page("Traffic", '<div class="err">That key is wrong.</div>' + login.format(days=days))
        body = stats_html(an.summary(days)).replace("href='?days=", "href='#' data-days='")
        # keep the key out of the address bar: range links re-post the form
        body += """<form id="rf" method="post" action="/stats" style="display:none">
<input name="key" value="%s"><input name="days" id="rd"></form>
<script>document.querySelectorAll('[data-days]').forEach(a=>a.onclick=ev=>{ev.preventDefault();
document.getElementById('rd').value=a.dataset.days;document.getElementById('rf').submit()})</script>""" % html.escape(key)
        resp = page("Traffic", body)
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Robots-Tag"] = "noindex"
        return resp

    @app.get("/stats", response_class=HTMLResponse)
    def stats_get(days: int = 30):
        return stats_page("", days)

    @app.post("/stats", response_class=HTMLResponse)
    def stats_post(key: str = Form(""), days: int = Form(30)):
        return stats_page(key, days)

    return an


SITE_SNIPPET = """<script>
/* Cookieless visit count for the College Poker Bot League. No cookies or storage; see /stats on the league server. */
(function(){try{var l=location,q=l.search,d={h:l.hostname,p:l.pathname,r:document.referrer,q:q};
var u="https://league.pokerbotleague.com/api/hit",b=JSON.stringify(d);
if(navigator.sendBeacon)navigator.sendBeacon(u,new Blob([b],{type:"text/plain"}));
else fetch(u,{method:"POST",body:b,mode:"no-cors",keepalive:true});
if(/utm_/.test(q))document.querySelectorAll('a[href*="league.pokerbotleague.com/register"]').forEach(function(a){
a.href=a.href.split("?")[0]+q});}catch(e){}})();
</script>"""
