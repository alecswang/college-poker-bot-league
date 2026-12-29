"""Leaderboard: milli-big-blinds won per hand (mbb/hand) with a 95% confidence interval."""
from __future__ import annotations

import html
import json
import math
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


def compute(store: Store, label: str = "nightly", window: int = 3, big_blind: int = 100) -> dict:
    nights = [n for n in store.nights(label) if n["status"].startswith("done")]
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
            "nights": len(nights), "rows": out, "generated_at": time.time()}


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
    return (style + '<h2>Past nights</h2><p class="sub">Standings for each night on its own, and every table\'s '
            'full hand history with all cards.</p><ul class="nights">' + "".join(rows) + "</ul>")


def render_night_body(night: dict) -> str:
    e = html.escape
    rows = []
    for a in night["rows"]:
        ci = f"&plusmn;{a['ci95']}" if a["ci95"] is not None else ""
        faults = a["timeouts"] + a["invalid"] + a["crashes"]
        rows.append(
            f"<tr><td>{a['rank'] or '&ndash;'}</td><td>{e(a['team'])}"
            f"{' <small>exhibition</small>' if a.get('exhibition') else ''}</td><td>{e(a['school'] or '')}</td>"
            f"<td class=n><b>{a['mbb_per_hand']:+.1f}</b> <small>{ci}</small></td><td class=n>{a['hands']:,}</td>"
            f"<td class=n>{a['vpip']:.0%} / {a['pfr']:.0%}</td><td class=n>{faults}</td></tr>")
    when = time.strftime("%b %d, %Y", time.gmtime(night["started_at"])) if night["started_at"] else ""
    return f"""<span class="season">Preseason</span><h1>Night {night['night']} &middot; {e(when)}</h1>
<p class="sub">This night's games on their own. The <a href="/">leaderboard</a> ranks bots on their last 3 nights.</p>
<div class="tablewrap"><table><tr><th>#</th><th>Team</th><th>School</th><th class=n>mbb/hand</th>
<th class=n>Hands</th><th class=n>VPIP / PFR</th><th class=n>Faults</th></tr>
{''.join(rows) or '<tr><td colspan=7>No results.</td></tr>'}</table></div>"""


def _fmt(v) -> str:
    return "" if v is None else f"{v:+.1f}"


def render_body(board: dict) -> str:
    e = html.escape
    rows = []
    for a in board["rows"]:
        ci = f"&plusmn;{a['ci95']}" if a["ci95"] is not None else ""
        faults = a["timeouts"] + a["invalid"] + a["crashes"]
        rows.append(
            f"<tr><td>{a['rank'] or '&ndash;'}</td><td>{e(a['team'])}"
            f"{' <small>exhibition</small>' if a.get('exhibition') else ''}</td><td>{e(a['school'] or '')}</td>"
            f"<td class=n><b>{a['mbb_per_hand']:+.1f}</b> <small>{ci}</small></td>"
            f"<td class=n>{_fmt(a['last_night'])}</td>"
            f"<td class=n>{a['season']:+.1f}</td><td class=n>{a['hands']:,}</td>"
            f"<td class=n>{a['vpip']:.0%} / {a['pfr']:.0%}</td><td class=n>{faults}</td></tr>")
    when = time.strftime("%b %d, %H:%M UTC", time.gmtime(board["generated_at"]))
    if rows:
        table = "\n".join(rows)
    else:
        table = ("<tr><td colspan=9>No results yet. The first nightly games run Dec 28 at 2 AM Pacific. "
                 "<a href=\"/register\">Sign up</a> and <a href=\"/submit\">upload a bot</a> to be on it.</td></tr>")
    nights = len(board.get("window_nights", []))
    return f"""<span class="season">Preseason · Dec 28 – Jan 13</span><h1>Leaderboard</h1>
<p class="sub">Ranked by milli-big-blinds won per hand (mbb/hand) over {"the last " + str(nights) + " nights" if nights > 1 else ("last night" if nights == 1 else "the last 3 nights")}.
6-max No-Limit Hold'em, 100 big blind stacks reset every hand, duplicate seating. &plusmn; is a 95% confidence interval.
Updated {when}. Past nights and full hand logs are below the table.</p>
<p class="sub">Prizes: a seat in the <a href="https://quantblueprint.com/" target="_blank" rel="noopener">Quant Blueprint</a> bootcamp and a custom poker set for first place, and 3 months of <a href="https://everythingquant.com" target="_blank" rel="noopener">EverythingQuant</a> Premium for everyone on the top three teams.</p>
<div class="tablewrap"><table><tr><th>#</th><th>Team</th><th>School</th><th class=n>mbb/hand</th><th class=n>Last night</th>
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
