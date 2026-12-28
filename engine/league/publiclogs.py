"""Public hand logs: after each night, every table's full hand history (all hole cards) goes into
one zip anyone can download from the leaderboard (/logs/night_N.zip). Teams use it to study other bots between nights.

Each table's log is the engine's own hands.jsonl.gz (one JSON object per hand: hand, deal, rotation,
board, hole_cards for every seat, payoffs, history, shown, players). players are the table ids p0-p5;
tables.json maps each id to its team. stderr and anything private never goes in."""
from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path

from .store import Store

README = """College Poker Bot League: full hand logs for night {night} ({label})

tables.json lists every table: round, table number, and who sat in each table id (p0 to p5).
"scored": false means an unscored filler seat (a copy of another bot, or a house bot).
tables/rRR_tTT.jsonl.gz has one JSON object per hand: hand, deal, rotation, board,
hole_cards (all six seats), payoffs, history, shown and players (table ids by seat).
Each table plays 100 deals 6 times; rotation r moves every bot one seat.
"""


def _players(store: Store, log_dir: Path, match_id: int) -> dict:
    with store.conn() as c:
        names = {r["id"]: r["name"] for r in c.execute("SELECT id, name FROM teams")}
        scored = c.execute("SELECT seat_slot, team_id FROM results WHERE match_id=?", (match_id,)).fetchall()
    pj = log_dir / "players.json"
    if pj.exists():
        out = {}
        for p in json.loads(pj.read_text()):
            tid = p.get("team_id")
            label = names.get(tid, p["name"]) if tid else p["name"]
            if not p.get("scored", True) and tid:
                label = f"copy of {label}"
            out[p["id"]] = {"team": label, "scored": bool(p.get("scored", True))}
        return out
    # older nights: only scored seats are in the database
    out = {f"p{j}": {"team": "unscored filler seat", "scored": False} for j in range(6)}
    for r in scored:
        out[f"p{r['seat_slot']}"] = {"team": names.get(r["team_id"], f"team {r['team_id']}"), "scored": True}
    return out


def export_night(store: Store, data_dir: Path, night_id: int) -> Path | None:
    with store.conn() as c:
        night = c.execute("SELECT id, label FROM nights WHERE id=?", (night_id,)).fetchone()
        rows = c.execute("SELECT id, round, table_no, log_dir, error FROM matches WHERE night_id=?"
                         " ORDER BY round, table_no", (night_id,)).fetchall()
    if not night:
        return None
    out_dir = Path(data_dir) / "public" / "logs"
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = out_dir / f".night_{night_id}.zip.tmp"
    tables = []
    with zipfile.ZipFile(tmp, "w") as z:
        z.writestr("README.txt", README.format(night=night_id, label=night["label"]), zipfile.ZIP_DEFLATED)
        for m in rows:
            d = Path(m["log_dir"] or "")
            src = d / "hands.jsonl.gz"
            if m["error"] or not src.exists():
                continue
            name = f"tables/r{m['round']:02d}_t{m['table_no']:02d}.jsonl.gz"
            z.write(src, name, zipfile.ZIP_STORED)        # already gzipped
            tables.append({"round": m["round"], "table": m["table_no"], "file": name,
                           "players": _players(store, d, m["id"])})
        z.writestr("tables.json", json.dumps({"night": night_id, "label": night["label"], "tables": tables},
                                             indent=1), zipfile.ZIP_DEFLATED)
    final = out_dir / f"night_{night_id}.zip"
    tmp.replace(final)
    return final


LOG_NAME = re.compile(r"^night_(\d{1,6})\.zip$")


def list_logs(data_dir: Path) -> list[tuple[int, Path]]:
    d = Path(data_dir) / "public" / "logs"
    if not d.exists():
        return []
    out = [(int(m.group(1)), p) for p in d.iterdir() if (m := LOG_NAME.match(p.name))]
    return sorted(out, reverse=True)
