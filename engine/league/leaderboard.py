"""Leaderboard: milli-big-blinds won per hand (mbb/hand) with a 95% confidence interval."""
from __future__ import annotations

import html
import json
import math
import re
import time
from collections import defaultdict
from pathlib import Path

from .store import Store


def _agg(rows, big_blind: int) -> dict:
    hands = sum(r["hands"] for r in rows)
    chips = sum(r["chips"] for r in rows)
    G = sum(r["groups"] for r in rows)
    S = sum(r["group_sum"] for r in rows)
    SS = sum(r["group_sumsq"] for r in rows)
    per_group = hands / G if G else 1
    mbb = chips / hands / big_blind * 1000 if hands else 0.0
    ci = None
    if G > 1:
        m = S / G
        var = max(0.0, (SS / G - m * m) * G / (G - 1))
        ci = 1.96 * math.sqrt(var / G) / per_group / big_blind * 1000
    return {
        "hands": hands, "mbb_per_hand": round(mbb, 1), "ci95": round(ci, 1) if ci is not None else None,
        "vpip": round(sum(r["vpip"] for r in rows) / hands, 3) if hands else 0,
        "pfr": round(sum(r["pfr"] for r in rows) / hands, 3) if hands else 0,
        "timeouts": sum(r["timeouts"] for r in rows), "invalid": sum(r["invalid"] for r in rows),
        "crashes": sum(r["crashes"] for r in rows),
        "benched_tables": sum(1 for r in rows if r["benched"]),
    }


def compute(store: Store, label: str = "nightly", window: int = 3, big_blind: int = 100,
            upto: int | None = None) -> dict:
    """The leaderboard; with `upto`, the leaderboard as it stood right after that night."""
    refresh_slugs(store)
    nights = [n for n in store.nights(label) if n["status"].startswith("done") and (upto is None or n["id"] <= upto)]
    if not nights:
        return {"label": label, "nights": [], "rows": [], "generated_at": time.time()}
    win = nights[-window:]
    last = nights[-1]
    rows_win = store.results_for_nights([n["id"] for n in win])
    rows_all = store.results_for_nights([n["id"] for n in nights])
    by_team = defaultdict(list)
    for r in rows_win:
        by_team[r["team_id"]].append(r)
    last_by_team = defaultdict(list)
    all_by_team = defaultdict(list)
    for r in rows_all:
        all_by_team[r["team_id"]].append(r)
        if r["night_id"] == last["id"]:
            last_by_team[r["team_id"]].append(r)
    out = []
    for team_id, rs in by_team.items():
        a = _agg(rs, big_blind)
        a.update(team_id=team_id, team=rs[0]["team_name"], school=rs[0]["school"],
                 last_night=_agg(last_by_team[team_id], big_blind)["mbb_per_hand"] if last_by_team[team_id] else None,
                 season=_agg(all_by_team[team_id], big_blind)["mbb_per_hand"],
                 nights_played=len({r["night_id"] for r in all_by_team[team_id]}))
        out.append(a)
    out.sort(key=lambda a: a["mbb_per_hand"], reverse=True)
    exh = store.exhibition_ids()
    i = 0
    for a in out:  # exhibition teams show on the board but take no rank (and so no finals spot)
        a["exhibition"] = a["team_id"] in exh
        if a["exhibition"]:
            a["rank"] = None
        else:
            i += 1
            a["rank"] = i
    return {"label": label, "window_nights": [n["id"] for n in win], "last_night": last["id"],
            "nights": len(nights), "rows": out, "generated_at": time.time(),
            "updated_at": last["finished_at"] or last["started_at"]}


def compute_night(store: Store, night_id: int, big_blind: int = 100) -> dict | None:
    """Standings for one finished night on its own."""
    night = next((n for n in store.nights() if n["id"] == night_id and n["status"].startswith("done")), None)
    if not night:
        return None
    by_team = defaultdict(list)
    for r in store.results_for_nights([night_id]):
        by_team[r["team_id"]].append(r)
    out = []
    for team_id, rs in by_team.items():
        a = _agg(rs, big_blind)
        a.update(team_id=team_id, team=rs[0]["team_name"], school=rs[0]["school"])
        out.append(a)
    out.sort(key=lambda a: a["mbb_per_hand"], reverse=True)
    exh = store.exhibition_ids()
    i = 0
    for a in out:
        a["exhibition"] = a["team_id"] in exh
        a["rank"] = None if a["exhibition"] else (i := i + 1)
    return {"night": night_id, "label": night["label"], "started_at": night["started_at"], "rows": out}


def nights_list_html(store: Store, data_dir: Path, label: str = "nightly", current: int | None = None) -> str:
    """Every finished night, newest first: a row with its own standings link and its hand-log download."""
    e = html.escape
    rows = []
    for n in reversed([n for n in store.nights(label) if n["status"].startswith("done")]):
        when = time.strftime("%b %d", time.gmtime(n["started_at"])) if n["started_at"] else ""
        z = Path(data_dir) / "public" / "logs" / f"night_{n['id']}.zip"
        dl = (f'<a class="dl" href="/logs/night_{n["id"]}.zip" download>'
              '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 2v8m0 0 3.5-3.5M8 10 4.5 6.5M3 13h10" '
              'fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>'
              f'Hand logs <span>{z.stat().st_size / 1e6:.1f} MB</span></a>' if z.exists()
              else '<span class="dl off">Hand logs coming soon</span>')
        title = f'<span class="nt">Night {n["id"]}</span><span class="nd">{e(when)}</span>'
        if n["id"] == current:
            left = f'<span class="nl cur">{title}<span class="tag">Viewing</span></span>'
        else:
            left = f'<a class="nl" href="/?night={n["id"]}">{title}<span class="go">Standings &rarr;</span></a>'
        rows.append(f"<li>{left}{dl}</li>")
    if not rows:
        return ""
    style = """<style>
ul.nights{list-style:none;padding:0;margin:14px 0 0;border-top:1px solid var(--line);max-width:640px}
ul.nights li{display:flex;align-items:center;justify-content:space-between;gap:12px 20px;flex-wrap:wrap;
padding:14px 2px;border-bottom:1px solid var(--line)}
ul.nights .nl{display:flex;align-items:baseline;gap:10px;text-decoration:none;color:var(--ink);white-space:nowrap}
ul.nights .nt{font:700 18px/1.2 'Times New Roman',Tinos,Times,serif}
ul.nights .nd{color:var(--soft);font-size:15px}
ul.nights .go{color:var(--blue);font-weight:600;font-size:15px}
ul.nights a.nl:hover .go{text-decoration:underline}
ul.nights .tag{font-size:13px;font-weight:600;color:#fff;background:var(--blue);padding:2px 8px;border-radius:999px}
ul.nights .dl{white-space:nowrap;display:inline-flex;align-items:center;gap:6px;font-size:15px;font-weight:600;color:var(--blue);
text-decoration:none;padding:6px 12px;border:1px solid var(--line);border-radius:999px;background:#fff}
ul.nights a.dl:hover{border-color:var(--blue);background:#eef4f1}
ul.nights .dl svg{width:15px;height:15px}
ul.nights .dl span{color:var(--soft);font-weight:400}
ul.nights .dl.off{color:var(--soft);font-weight:400;border-style:dashed}
</style>"""
    return style + '<h2>Past nights</h2><ul class="nights">' + "".join(rows) + "</ul>"


def render_night_body(night: dict) -> str:
    e = html.escape
    rows = []
    for a in night["rows"]:
        ci = f"&plusmn;{a['ci95']}" if a["ci95"] is not None else ""
        faults = a["timeouts"] + a["invalid"] + a["crashes"]
        rows.append(
            f"<tr data-q=\"{e((a['team'] + ' ' + (a['school'] or '')).lower())}\"><td>{a['rank'] or '&ndash;'}</td>"
            f"<td><a class=tl href=\"{team_path(a['team_id'], a['team'])}?night={night['night']}\">{e(a['team'])}</a>"
            f"{' <small>exhibition</small>' if a.get('exhibition') else ''}</td><td>{e(a['school'] or '')}</td>"
            f"<td class=n><b>{a['mbb_per_hand']:+.1f}</b> <small>{ci}</small></td><td class=n>{a['hands']:,}</td>"
            f"<td class=n>{a['vpip']:.0%} / {a['pfr']:.0%}</td><td class=n>{faults}</td></tr>")
    when = time.strftime("%b %d, %Y", time.gmtime(night["started_at"])) if night["started_at"] else ""
    return f"""<span class="season">Preseason</span><h1>Night {night['night']} &middot; {e(when)}</h1>
{SEARCH if rows else ''}<div class="tablewrap"><table class="board"><tr><th>#</th><th>Team</th><th>School</th><th class=n>mbb/hand</th>
<th class=n>Hands</th><th class=n>VPIP / PFR</th><th class=n>Faults</th></tr>
{''.join(rows) or '<tr><td colspan=7>No results.</td></tr>'}</table></div>"""


SEARCH = """<style>
.find{margin:18px 0 8px}
.find input{width:100%;max-width:360px;font:inherit;padding:9px 12px;border:1px solid #b9c2bd;border-radius:0;background:#fff;color:var(--ink);
-webkit-appearance:none;appearance:none;box-shadow:none}
.find input:focus{outline:none;border-color:var(--ink);box-shadow:none}
table.board a.tl{color:var(--ink);text-decoration:none;font-weight:600}
table.board a.tl:hover{color:var(--blue);text-decoration:underline}
</style>
<div class="find"><input type="text" id="find" placeholder="Find your team or school" aria-label="Find your team or school"
autocomplete="off" spellcheck="false"></div>
<script>
(() => {
  const box = document.getElementById("find");
  const norm = t => t.toLowerCase().normalize("NFKD").replace(/[\\u0300-\\u036f]/g, "").replace(/[^a-z0-9]+/g, " ").trim();
  const near = (a, b) => {           // one typo allowed in words of 4+ letters ("ender" finds "ander")
    if (Math.abs(a.length - b.length) > 1) return false;
    let i = 0, j = 0, d = 0;
    while (i < a.length && j < b.length) {
      if (a[i] === b[j]) { i++; j++; continue; }
      if (++d > 1) return false;
      if (a.length > b.length) i++; else if (b.length > a.length) j++; else { i++; j++; }
    }
    return d + (a.length - i) + (b.length - j) <= 1;
  };
  const hit = (q, text) => {
    const words = text.split(" ");
    return q.split(" ").every(t => text.includes(t) ||
      (t.length >= 4 && words.some(w => near(t, w) || near(t, w.slice(0, t.length)))));
  };
  const run = () => {
    const rows = [...document.querySelectorAll("table.board tr[data-q]")];
    const q = norm(box.value);
    for (const r of rows) r.hidden = !!q && !hit(q, norm(r.dataset.q));
    const u = new URL(location); q ? u.searchParams.set("q", box.value.trim()) : u.searchParams.delete("q");
    history.replaceState(null, "", u);
  };
  box.addEventListener("input", run);
  const q0 = new URLSearchParams(location.search).get("q");
  if (q0) { box.value = q0; document.readyState === "loading" ? document.addEventListener("DOMContentLoaded", run) : run(); }
})();
</script>"""


def updated(ts: float) -> str:
    """'Dec 29, 2:43 AM PT'"""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    d = datetime.fromtimestamp(ts, ZoneInfo("America/Los_Angeles"))
    return d.strftime("%b %-d, %-I:%M %p PT")


def _fmt(v) -> str:
    return "" if v is None else f"{v:+.1f}"


def render_body(board: dict) -> str:
    e = html.escape
    rows = []
    multi = len(board.get("window_nights", [])) > 1
    for a in board["rows"]:
        ci = f"&plusmn;{a['ci95']}" if a["ci95"] is not None else ""
        faults = a["timeouts"] + a["invalid"] + a["crashes"]
        rows.append(
            f"<tr data-q=\"{e((a['team'] + ' ' + (a['school'] or '')).lower())}\"><td>{a['rank'] or '&ndash;'}</td>"
            f"<td><a class=tl href=\"{team_path(a['team_id'], a['team'])}\">{e(a['team'])}</a>"
            f"{' <small>exhibition</small>' if a.get('exhibition') else ''}</td><td>{e(a['school'] or '')}</td>"
            f"<td class=n><b>{a['mbb_per_hand']:+.1f}</b> <small>{ci}</small></td>"
            + (f"<td class=n>{_fmt(a['last_night'])}</td>" if multi else "") +
            f"<td class=n>{a['season']:+.1f}</td><td class=n>{a['hands']:,}</td>"
            f"<td class=n>{a['vpip']:.0%} / {a['pfr']:.0%}</td><td class=n>{faults}</td></tr>")
    if rows:
        table = "\n".join(rows)
    else:
        table = ("<tr><td colspan=9>No results yet. The first nightly games run Dec 28 at 2 AM Pacific. "
                 "<a href=\"/register\">Sign up</a> and <a href=\"/submit\">upload a bot</a> to be on it.</td></tr>")
    nights = len(board.get("window_nights", []))
    return f"""<span class="season">Preseason · Dec 28 – Jan 13</span><h1>Leaderboard</h1>
<p class="sub">Updated {updated(board.get("updated_at") or board["generated_at"])}</p>
{board_tabs("teams")}
{SEARCH if rows else ''}<div class="tablewrap"><table class="board"><tr><th>#</th><th>Team</th><th>School</th><th class=n>mbb/hand</th>{"<th class=n>Last night</th>" if multi else ""}
<th class=n>Season</th><th class=n>Hands</th><th class=n>VPIP / PFR</th><th class=n>Faults</th></tr>
{table}</table></div>"""


def render_html(board: dict, title: str = "Leaderboard") -> str:
    from .layout import render
    return render(title, render_body(board), "leaderboard", wide=True)


def publish(store: Store, out_dir: Path, label: str = "nightly", window: int = 3, big_blind: int = 100) -> dict:
    board = compute(store, label, window, big_blind)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"leaderboard_{label}.json").write_text(json.dumps(board, indent=2))
    (out_dir / f"leaderboard_{label}.html").write_text(render_html(board))
    return board


# ---------- per-team view: one team's rank on every night (team pages, result cards, results email) ----------
_NIGHTS_CACHE: dict = {}


def all_nights(store: Store, label: str = "nightly", big_blind: int = 100, window: int = 1) -> list[dict]:
    """The leaderboard as it stood right after each finished night, oldest first (what the team pages,
    result cards and results email show, so their ranks match the public leaderboard). Cached until the
    set of nights, exhibition teams or withdrawn teams changes."""
    nights = [n for n in store.nights(label) if n["status"].startswith("done")]
    with store.conn() as c:
        flags = tuple(tuple(r) for r in c.execute("SELECT id, exhibition, disabled FROM teams "
                                                   "WHERE exhibition=1 OR disabled=1 ORDER BY id"))
    key = (str(store.path), label, big_blind, window, tuple(n["id"] for n in nights), flags)
    hit = _NIGHTS_CACHE.get(key)
    if hit is None:
        hit = []
        for n in nights:
            b = compute(store, label, window, big_blind, upto=n["id"])
            hit.append({"night": n["id"], "started_at": n["started_at"], "rows": b["rows"],
                        "window": len(b.get("window_nights", []))})
        _NIGHTS_CACHE.clear()
        _NIGHTS_CACHE[key] = hit
    return hit


def night_entry(night: dict, team_id: int) -> dict | None:
    """One team's leaderboard line right after one night: rank (None for exhibition teams) of how many ranked
    teams, its leaderboard score (last up-to-3 nights) and that night's own score."""
    ranked = sum(1 for a in night["rows"] if a.get("rank"))
    for a in night["rows"]:
        if a["team_id"] == team_id:
            return {"night": night["night"], "started_at": night["started_at"], "rank": a.get("rank"), "of": ranked,
                    "mbb": a["mbb_per_hand"], "ci95": a["ci95"], "night_mbb": a["last_night"],
                    "window": night["window"], "exhibition": a.get("exhibition", False),
                    "team": a["team"], "school": a["school"], "hands": a.get("hands", 0),
                    "vpip": a.get("vpip", 0), "pfr": a.get("pfr", 0),
                    "faults": a.get("timeouts", 0) + a.get("invalid", 0) + a.get("crashes", 0)}
    return None


def team_history(store: Store, team_id: int, label: str = "nightly", big_blind: int = 100,
                 window: int = 1) -> list[dict]:
    return [x for x in (night_entry(n, team_id) for n in all_nights(store, label, big_blind, window)) if x]


def slug(name: str) -> str:
    import re
    s = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    return s[:60] or "team"


_SLUG_IDS: dict[str, list[int]] = {}


def refresh_slugs(store: Store) -> None:
    """Remember which team names share a slug, so team_path can tell them apart. Team links are the
    name alone (no signup number); only a team whose name slugs the same as an older team's gets a
    short suffix."""
    ids: dict[str, list[int]] = {}
    with store.conn() as c:
        for tid, name in c.execute("SELECT id, name FROM teams ORDER BY id"):
            ids.setdefault(slug(name), []).append(tid)
    _SLUG_IDS.clear()
    _SLUG_IDS.update(ids)


def team_ref(team_id: int, name: str) -> str:
    s = slug(name)
    same = _SLUG_IDS.get(s) or []
    if len(same) > 1 and int(team_id) != same[0]:
        import hashlib
        s += "-" + hashlib.sha1(f"league-team-{int(team_id)}".encode()).hexdigest()[:5]
    return s


def team_path(team_id: int, name: str) -> str:
    return f"/team/{team_ref(team_id, name)}"


def find_team(store: Store, ref: str):
    """(team, redirect_path). A current link gives the team and None; an old /team/<id>-<slug> link
    gives the team and the path to redirect to; anything else gives (None, None)."""
    refresh_slugs(store)
    ref = (ref or "").lower()
    with store.conn() as c:
        teams = c.execute("SELECT id, name FROM teams").fetchall()
    for tid, name in teams:
        if team_ref(tid, name) == ref:
            return store.team(tid), None
    m = re.match(r"^(\d+)(?:-|$)", ref)
    if m:
        team = store.team(int(m.group(1)))
        if team:
            return team, team_path(team["id"], team["name"])
    return None, None


def team_versions(store: Store, team_id: int) -> list[dict]:
    """The team's bot versions that passed their checks, oldest first, with the nights each one played."""
    with store.conn() as c:
        subs = c.execute("SELECT id, created_at, status FROM submissions WHERE team_id=? "
                         "AND status IN ('active','replaced') ORDER BY created_at", (team_id,)).fetchall()
        played: dict[int, set] = {}
        for sid, nid in c.execute("SELECT DISTINCT r.submission_id, r.night_id FROM results r JOIN nights n "
                                  "ON n.id=r.night_id WHERE r.team_id=? AND n.label='nightly'", (team_id,)):
            played.setdefault(sid, set()).add(nid)
    return [{"version": i, "id": sid, "uploaded": at, "current": st == "active",
             "nights": sorted(played.get(sid, ()))} for i, (sid, at, st) in enumerate(subs, 1)]


def _nights_text(nights: list[int]) -> str:
    if not nights:
        return "Not played yet"
    runs, start, prev = [], nights[0], nights[0]
    for n in nights[1:] + [None]:
        if n is not None and n == prev + 1:
            prev = n
            continue
        runs.append(f"{start}" if start == prev else f"{start}\u2013{prev}")
        if n is not None:
            start = prev = n
    return ("Night " if len(nights) == 1 else "Nights ") + ", ".join(runs)


def _pt(ts: float, fmt: str = "%b %-d") -> str:
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo
    return datetime.fromtimestamp(ts, timezone.utc).astimezone(ZoneInfo("America/Los_Angeles")).strftime(fmt)


def render_team_body(team, board_row: dict | None, ranked_total: int, history: list[dict], shown: dict | None,
                     public_url: str, school_line: str = "", versions: list[dict] | None = None) -> str:
    """One team's own page: its result card to share first, then a few numbers, its nights and its bot versions."""
    from urllib.parse import quote
    e = html.escape
    name, school = team["name"], team["school"] or ""
    path = team_path(team["id"], name)
    versions = versions or []
    head = (f'<span class="season">College Poker Bot League · Preseason</span><h1>{e(name)}</h1>'
            + (f'<p class="sub">{e(school)}</p>' if school else ""))
    if not history:
        return head + ('<p>No games yet. Every team with a bot that passed its checks plays each night at 2 AM PT, '
                       'and its results show here the next morning.</p>'
                       '<p><a class="btn main" href="/submit">Upload your bot</a><a class="btn" href="/">Leaderboard</a></p>')
    style = """<style>
img.card{display:block;width:100%;max-width:760px;height:auto;border:1px solid var(--line);margin:18px 0 12px}
.share{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 6px}.share .btn{margin:0}.share button.btn{font-family:inherit}
.facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:0;margin:28px 0 8px;border-top:2px solid var(--ink);border-bottom:1px solid var(--line)}
.fact{padding:14px 14px 14px 0}
.fl{font-size:12px;font-weight:700;letter-spacing:.09em;text-transform:uppercase;color:var(--soft)}
.fv{font:700 26px/1.2 'Times New Roman',Tinos,Times,serif;margin-top:4px;white-space:nowrap}.fv small{font:500 15px 'Instrument Sans',system-ui,sans-serif;color:var(--soft)}
table.hist tr.cur td{background:#eef4f1}
.tag{display:inline-block;font-size:12px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:var(--green,#1f5f45);border:1px solid currentColor;padding:1px 6px;margin-left:6px}
p.about{color:var(--soft);font-size:15px;margin-top:26px}
</style>"""
    card = ""
    if shown:
        q = f"?night={shown['night']}"
        page_url = f"{public_url}{path}{q}"
        img = f"{path}/card.png{q}"
        what = (f"#{shown['rank']} of {shown['of']}" if shown["rank"] else "an exhibition bot")
        post = f"{name} is {what} after Night {shown['night']} of the College Poker Bot League."
        li = "https://www.linkedin.com/sharing/share-offsite/?url=" + quote(page_url, safe="")
        xs = "https://x.com/intent/tweet?text=" + quote(post, safe="") + "&url=" + quote(page_url, safe="")
        alt = f"{name}: Night {shown['night']}, {what}, {shown['mbb']:+.1f} mbb/hand"
        card = (f'<img class="card" src="{img}" width="1200" height="630" alt="{e(alt)}">'
                f'<div class="share"><a class="btn main" href="{e(li)}" target="_blank" rel="noopener">Share on LinkedIn</a>'
                f'<a class="btn" href="{e(xs)}" target="_blank" rel="noopener">Share on X</a>'
                f'<a class="btn" href="{img}" download="{e(slug(name))}-night-{shown["night"]}.png">Download</a>'
                f'<button class="btn" type="button" id="copylink" data-url="{e(page_url)}">Copy link</button></div>'
                '<script>document.getElementById("copylink").onclick=async ev=>{try{await navigator.clipboard.writeText(ev.target.dataset.url);'
                'ev.target.textContent="Link copied"}catch(_){prompt("Copy this link",ev.target.dataset.url)}}</script>')

    def fact(label, value):
        return f'<div class="fact"><div class="fl">{e(label)}</div><div class="fv">{value}</div></div>'
    s = shown or history[-1]
    facts = [fact(f"Night {s['night']}", (f"#{s['rank']} <small>of {s['of']}</small>" if s["rank"] else "Exhibition")),
             fact("Score", f"{s['mbb']:+.1f} <small>mbb/hand</small>")]
    if school_line:
        _, _, pos = school_line.rpartition(": ")
        a, _, b = pos.partition(" of ")
        facts.append(fact("School", f"{e(a)} <small>of {e(b.replace(' schools', ''))}</small>"))
    facts.append(fact("Hands played", f"{sum(h.get('hands', 0) for h in history):,}"))

    rows = []
    for h in reversed(history):
        cur = shown and h["night"] == shown["night"]
        beat = (h["of"] - h["rank"]) if h["rank"] else None
        rows.append(f"<tr{' class=cur' if cur else ''}><td>Night {h['night']} <small>{e(_pt(h['started_at'])) if h['started_at'] else ''}</small></td>"
                    f"<td class=n>{('#' + str(h['rank']) + ' <small>of ' + str(h['of']) + '</small>') if h['rank'] else '&ndash;'}</td>"
                    f"<td class=n><b>{h['mbb']:+.1f}</b></td>"
                    f"<td class=n>{beat if beat is not None else '&ndash;'}</td>"
                    f"<td class=n>{h.get('hands', 0):,}</td>"
                    f"<td><a href=\"{path}?night={h['night']}\">Card</a></td></tr>")
    nights_html = ('<h2>Nights</h2><div class="tablewrap"><table class="hist"><tr><th>Night</th><th class=n>Rank</th>'
                   '<th class=n>mbb/hand</th><th class=n>Bots beaten</th><th class=n>Hands</th><th></th></tr>'
                   + "".join(rows) + "</table></div>")
    vers_html = ""
    shown_v = [v for v in versions if v["nights"] or v["current"]]
    if shown_v:
        vrows = "".join(f"<tr><td>Version {i}{' <span class=tag>Current</span>' if v['current'] else ''}</td>"
                        f"<td>{e(_pt(v['uploaded']))}</td><td>{e(_nights_text(v['nights']) if v['nights'] else 'Plays next night')}</td></tr>"
                        for i, v in reversed(list(enumerate(shown_v, 1))))
        other = len(versions) - len(shown_v)
        note = (f'<p class="soft">Plus {other} upload{"s" if other != 1 else ""} replaced before playing a night.</p>' if other else "")
        vers_html = ('<h2>Bot versions</h2><div class="tablewrap"><table class="hist"><tr><th>Version</th><th>Uploaded</th>'
                     '<th>Played</th></tr>' + vrows + "</table></div>" + note)
    hpn = f" {s['hands']:,} hands a night," if s.get("hands") else ""
    about = (f'<p class="about">Bots play 6-max No-Limit Hold\'em against each other every night at 2 AM PT,{hpn} with seats '
             'rotated so every bot plays every seat on the same cards. Scores are in mbb/hand, thousandths of a big blind won per hand. '
             '<a href="/">Leaderboard</a> · <a href="https://pokerbotleague.com/rules/">Rules</a></p>')
    return head + style + card + '<div class="facts">' + "".join(facts) + "</div>" + nights_html + vers_html + about


# ---------- school vs school: each school's top 3 ranked bots, averaged (empty slots count as 0) ----------
PUBLIC_MAIL = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com", "icloud.com",
               "me.com", "proton.me", "protonmail.com", "aol.com", "qq.com", "163.com"}


def school_key(team) -> tuple[str, str]:
    """(key, name) for grouping teams by school: the contact email's school domain where it is one
    (cs.cornell.edu and cornell.edu are one school), else the typed school name."""
    from collections import Counter  # noqa: F401
    from .schools import DOMAIN_NAMES
    from .store import _base_domain
    dom = (team["contact"] or "").rsplit("@", 1)[-1].lower()
    typed = " ".join((team["school"] or "").split()).split(" / ")[0][:60]
    if dom and "." in dom and dom not in PUBLIC_MAIL:
        base = _base_domain(dom)
        if base not in PUBLIC_MAIL:
            return "d:" + base, DOMAIN_NAMES.get(base, "")
    return "n:" + typed.lower(), typed


def compute_schools(store: Store, board: dict, top: int = 3) -> list[dict]:
    from collections import Counter
    groups: dict[str, dict] = {}
    for a in board["rows"]:
        if not a.get("rank"):
            continue
        team = store.team(a["team_id"])
        key, name = school_key(team)
        if key == "n:":
            continue
        g = groups.setdefault(key, {"key": key, "name": name, "names": Counter(), "teams": []})
        if a["school"]:
            g["names"][" ".join(a["school"].split()).split(" / ")[0][:60]] += 1
        g["teams"].append(a)
    out = []
    for g in groups.values():
        name = g["name"] or (min(g["names"].most_common(), key=lambda kv: (-kv[1], len(kv[0])))[0] if g["names"] else "")
        best = sorted(g["teams"], key=lambda a: a["mbb_per_hand"], reverse=True)
        score = sum(a["mbb_per_hand"] for a in best[:top]) / top
        out.append({"school": name or g["key"][2:], "score": round(score, 1), "teams": len(best),
                    "best": best[0], "counted": best[:top], "all": best, "team_ids": {a["team_id"] for a in best}})
    out.sort(key=lambda s: (-s["score"], -s["teams"], s["school"].lower()))
    for i, s in enumerate(out, 1):
        s["rank"] = i
    return out


def board_tabs(current: str) -> str:
    tabs = [("teams", "/", "Teams"), ("schools", "/schools", "Schools")]
    links = "".join(f'<a href="{href}"{" aria-current=page" if key == current else ""}>{label}</a>' for key, href, label in tabs)
    return """<style>
.tabs{display:flex;gap:4px;margin:18px 0 0;border-bottom:2px solid var(--line)}
.tabs a{padding:10px 16px;font-weight:700;text-decoration:none;color:var(--soft);margin-bottom:-2px;border-bottom:3px solid transparent}
.tabs a:hover{color:var(--ink)}
.tabs a[aria-current]{color:var(--ink);border-bottom-color:var(--red)}
</style><nav class="tabs" aria-label="Leaderboards">""" + links + "</nav>"


def render_schools_body(schools: list[dict], board: dict, top: int = 3) -> str:
    e = html.escape
    rows = []
    for s in schools:
        b = s["best"]
        counted = ", ".join(f"{a['mbb_per_hand']:+.1f}" for a in s["counted"]) + (", 0" * (top - len(s["counted"])))
        k = f"s{s['rank']}"
        names = " ".join(a["team"].lower() for a in s["all"])
        rows.append(f"<tr data-q=\"{e(s['school'].lower() + ' ' + names)}\"><td>{s['rank']}</td>"
                    f"<td><button type=button class=sx aria-expanded=false data-k={k}>{e(s['school'])}</button></td>"
                    f"<td class=n><b>{s['score']:+.1f}</b> <small>({counted})</small></td><td class=n>{s['teams']}</td>"
                    f"<td><a class=tl href=\"{team_path(b['team_id'], b['team'])}\">{e(b['team'])}</a> "
                    f"<small>#{b['rank']}, {b['mbb_per_hand']:+.1f}</small></td></tr>")
        for a in s["all"]:
            rows.append(f"<tr class=sub data-of={k} hidden><td></td><td colspan=2><a class=tl href=\"{team_path(a['team_id'], a['team'])}\">"
                        f"{e(a['team'])}</a></td><td class=n>#{a['rank']}</td><td>{a['mbb_per_hand']:+.1f} mbb/hand</td></tr>")
    table = "\n".join(rows) or "<tr><td colspan=5>No results yet.</td></tr>"
    table += """</table></div><style>
button.sx{all:unset;cursor:pointer;font-weight:700}button.sx::before{content:"\\25B8";display:inline-block;width:1em;color:var(--soft)}
button.sx[aria-expanded=true]::before{content:"\\25BE"}button.sx:hover{color:var(--blue)}button.sx:focus-visible{outline:2px solid var(--blue)}
table.board tr.sub td{background:#f6f8f7;font-size:15px;padding-top:6px;padding-bottom:6px}
</style><script>
document.querySelectorAll("button.sx").forEach(b => b.onclick = () => {
  const open = b.getAttribute("aria-expanded") !== "true"; b.setAttribute("aria-expanded", open);
  document.querySelectorAll(`tr.sub[data-of="${b.dataset.k}"]`).forEach(r => r.hidden = !open);
});
</script><div><table hidden>"""
    return f"""<span class="season">Preseason · Dec 28 – Jan 13</span><h1>School vs school</h1>
<p class="sub">A school's score is the average of its top {top} bots; missing spots count as 0. Updated {updated(board.get("updated_at") or board["generated_at"])}</p>
{board_tabs("schools")}
{SEARCH.replace("Find your team or school", "Find your school or team") if rows else ''}
<div class="tablewrap"><table class="board"><tr><th>#</th><th>School</th><th class=n>Score <small>(top {top})</small></th>
<th class=n>Teams</th><th>Best team</th></tr>
{table}</table></div>"""
