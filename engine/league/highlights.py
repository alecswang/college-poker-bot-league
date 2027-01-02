"""A night's highlights for the Discord post: who climbed, who fell, and the biggest pots,
each pot linked to a one-hand replay page (/hand/N/rRR_tTT/H). Built from the public hand logs."""
from __future__ import annotations

import gzip
import html
import json
import re
from pathlib import Path

from .leaderboard import compute_night, team_path
from .store import Store

SUITS = {"s": "♠", "h": "♥", "d": "♦", "c": "♣"}
TABLE = re.compile(r"^r(\d{2})_t(\d{2})$")


def _tables(store: Store, night_id: int):
    with store.conn() as c:
        return c.execute("SELECT id, round, table_no, log_dir, error FROM matches WHERE night_id=? "
                         "ORDER BY round, table_no", (night_id,)).fetchall()


def _seat_names(store: Store, log_dir: Path) -> dict:
    """table id (p0..p5) -> (label, team_id or None, scored)."""
    with store.conn() as c:
        names = {r["id"]: r["name"] for r in c.execute("SELECT id, name FROM teams")}
    out = {}
    pj = log_dir / "players.json"
    if pj.exists():
        for p in json.loads(pj.read_text()):
            tid = p.get("team_id")
            label = names.get(tid, p["name"]) if tid else ("house bot" if str(p["name"]).startswith("house") else p["name"])
            out[p["id"]] = (label, tid, bool(p.get("scored", True)))
    return out


def _movers(store: Store, night_id: int, big_blind: int) -> tuple[list, list]:
    now = compute_night(store, night_id, big_blind)
    prev_ids = [n["id"] for n in store.nights() if n["id"] < night_id and n["status"].startswith("done")
                and n["label"] == (now or {}).get("label")]
    if not now or not prev_ids:
        return [], []
    before = compute_night(store, prev_ids[-1], big_blind) or {"rows": []}
    was = {r["team_id"]: r["rank"] for r in before["rows"] if r["rank"]}
    moves = [{"team": r["team"], "team_id": r["team_id"], "from": was[r["team_id"]], "to": r["rank"],
              "mbb": round(r["mbb_per_hand"], 1)}
             for r in now["rows"] if r["rank"] and r["team_id"] in was]
    up = sorted([m for m in moves if m["from"] > m["to"]], key=lambda m: m["to"] - m["from"])[:3]
    down = sorted([m for m in moves if m["from"] < m["to"]], key=lambda m: m["from"] - m["to"])[:2]
    return up, down


def _big_pots(store: Store, night_id: int, big_blind: int, top: int = 3) -> list:
    best = []
    for m in _tables(store, night_id):
        d = Path(m["log_dir"] or "")
        src = d / "hands.jsonl.gz"
        if m["error"] or not src.exists():
            continue
        seats = _seat_names(store, d)
        with gzip.open(src, "rt") as f:
            for line in f:
                h = json.loads(line)
                pot = sum(p for p in h["payoffs"] if p > 0)
                if len(best) >= top * 4 and pot <= best[-1]["pot"]:
                    continue
                ids = h["players"]
                win = max(range(len(ids)), key=lambda s: h["payoffs"][s])
                lose = min(range(len(ids)), key=lambda s: h["payoffs"][s])
                w, lo = seats.get(ids[win], (ids[win], None, False)), seats.get(ids[lose], (ids[lose], None, False))
                if not (w[1] or lo[1]):
                    continue  # house bots only
                best.append({"pot": pot, "pot_bb": round(pot / big_blind, 1),
                             "table": f"r{m['round']:02d}_t{m['table_no']:02d}", "hand": h["hand"],
                             "winner": w[0], "winner_id": w[1], "loser": lo[0], "loser_id": lo[1],
                             "showdown": bool(h.get("shown"))})
                best.sort(key=lambda x: -x["pot"])
                del best[top * 4:]
    out, seen = [], set()
    for b in best:  # one pot per table, so the post isn't three replays of one duel
        if b["table"] in seen:
            continue
        seen.add(b["table"])
        b["url"] = f"/hand/{night_id}/{b['table']}/{b['hand']}"
        out.append(b)
        if len(out) == top:
            break
    return out


def night_highlights(store: Store, data_dir: Path, night_id: int, big_blind: int = 100) -> dict | None:
    night = next((n for n in store.nights() if n["id"] == night_id and n["status"].startswith("done")), None)
    if not night:
        return None
    cache = Path(data_dir) / "nights" / str(night_id) / "highlights.json"
    if cache.exists():
        try:
            return json.loads(cache.read_text())
        except Exception:
            pass
    up, down = _movers(store, night_id, big_blind)
    out = {"night": night_id, "climbers": up, "fallers": down, "hands": _big_pots(store, night_id, big_blind)}
    for lst in (up, down):
        for m in lst:
            m["path"] = team_path(m["team_id"], m["team"])
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(out))
    except Exception:
        pass
    return out


# ---------- one-hand replay page ----------
def _card(c: str) -> str:
    if not c or len(c) < 2:
        return html.escape(c or "")
    r, s = c[:-1].upper().replace("T", "10"), c[-1].lower()
    red = s in "hd"
    return f'<span class="cd{" red" if red else ""}">{html.escape(r)}{SUITS.get(s, s)}</span>'


def find_hand(store: Store, night_id: int, table: str, hand_no: int):
    m = TABLE.match(table or "")
    if not m:
        return None, None
    rnd, tno = int(m.group(1)), int(m.group(2))
    row = next((t for t in _tables(store, night_id) if t["round"] == rnd and t["table_no"] == tno and not t["error"]), None)
    if not row:
        return None, None
    d = Path(row["log_dir"] or "")
    src = d / "hands.jsonl.gz"
    if not src.exists():
        return None, None
    with gzip.open(src, "rt") as f:
        for line in f:
            h = json.loads(line)
            if h["hand"] == hand_no:
                return h, _seat_names(store, d)
    return None, None


def render_hand_body(night_id: int, table: str, h: dict, seats: dict, big_blind: int, stack: int = 10000) -> str:
    e = html.escape
    ids = h["players"]
    n = len(ids)
    names = [seats.get(p, (p, None, False)) for p in ids]

    def who(s):
        label, tid, scored = names[s]
        shown = label if scored or not tid else f"copy of {label}"
        return (f'<a href="{e(team_path(tid, label))}">{e(shown)}</a>' if tid else e(shown))
    pos = ["SB", "BB"] + ["UTG", "MP", "CO", "BTN"][-(n - 2):] if n > 2 else ["BTN/SB", "BB"]
    rows = []
    for s in range(n):
        pay = h["payoffs"][s]
        cls = " class=win" if pay > 0 else ""
        cards = "".join(_card(c) for c in (h.get("hole_cards") or [[]] * n)[s])
        rows.append(f"<tr{cls}><td>{e(pos[s])}</td><td>{who(s)}</td><td>{cards}</td>"
                    f"<td class=n>{pay / big_blind:+.1f} bb</td></tr>")
    streets, lines = ["preflop", "flop", "turn", "river"], []
    board = h.get("board") or []
    shown_board = {"flop": board[:3], "turn": board[3:4], "river": board[4:5]}
    for st in streets:
        acts = [a for a in h["history"] if a["street"] == st]
        if not acts:
            continue
        head = st.capitalize() + ("" if st == "preflop" else " " + "".join(_card(c) for c in shown_board[st]))
        items = []
        for a in acts:
            amt = f" {a['amount'] / big_blind:g} bb" if a.get("amount") else ""
            verb = {"raise": "raises to"}.get(a["action"], a["action"] + "s")
            auto = " <small>(no valid reply, auto)</small>" if a.get("auto") else ""
            items.append(f"<li><b>{e(pos[a['seat']])}</b> {who(a['seat'])} {e(verb)}{e(amt)}{auto}</li>")
        lines.append(f"<h3>{head}</h3><ol class=acts>{''.join(items)}</ol>")
    pot = sum(p for p in h["payoffs"] if p > 0)
    style = """<style>
.cd{display:inline-block;min-width:2.1em;padding:1px 4px;margin:0 3px 0 0;border:1px solid var(--line);background:#fff;
font-weight:700;text-align:center;font-variant-numeric:tabular-nums}.cd.red{color:#c8262c}
table.hand td{padding:7px 10px;border-bottom:1px solid var(--line)}table.hand tr.win td{background:#eef6f1}
ol.acts{margin:6px 0 16px;padding-left:20px}ol.acts li{margin:3px 0}h3{margin:18px 0 4px;font-size:var(--t4)}
</style>"""
    return (style + f'<p class="sub"><a href="/?night={night_id}">Night {night_id}</a> · table {e(table)} · hand {h["hand"]}'
            f' · pot {pot / big_blind:g} bb</p><h1>Hand replay</h1>'
            f'<div class="tablewrap"><table class="hand">{"".join(rows)}</table></div>' + "".join(lines) +
            f'<p class="sub">Every hand of the night is in the <a href="/logs/night_{night_id}.zip">hand logs</a>. '
            f'Stacks reset to {stack / big_blind:g} bb every hand.</p>')
