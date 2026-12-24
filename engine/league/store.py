"""SQLite storage: teams, submissions, nights, matches and per-bot results."""
from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS teams (
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, school TEXT DEFAULT '',
  contact TEXT DEFAULT '', token_hash TEXT NOT NULL, created_at REAL NOT NULL,
  disabled INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS submissions (
  id INTEGER PRIMARY KEY, team_id INTEGER NOT NULL REFERENCES teams(id),
  created_at REAL NOT NULL, status TEXT NOT NULL,   -- pending|checking|active|replaced|failed
  sha256 TEXT, path TEXT, report TEXT DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS nights (
  id INTEGER PRIMARY KEY, label TEXT NOT NULL, seed INTEGER NOT NULL,
  started_at REAL, finished_at REAL, status TEXT NOT NULL, settings TEXT DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS matches (
  id INTEGER PRIMARY KEY, night_id INTEGER NOT NULL REFERENCES nights(id),
  round INTEGER, table_no INTEGER, seed INTEGER, seconds REAL, log_dir TEXT, error TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS results (
  id INTEGER PRIMARY KEY, match_id INTEGER NOT NULL REFERENCES matches(id),
  night_id INTEGER NOT NULL, submission_id INTEGER, team_id INTEGER, seat_slot INTEGER,
  hands INTEGER, chips INTEGER, groups INTEGER, group_sum REAL, group_sumsq REAL,
  vpip INTEGER, pfr INTEGER, timeouts INTEGER, invalid INTEGER, crashes INTEGER, benched TEXT
);
CREATE INDEX IF NOT EXISTS results_night ON results(night_id);
CREATE INDEX IF NOT EXISTS subs_team ON submissions(team_id);
"""


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Store:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.data_dir / "league.sqlite3"
        with self.conn() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def conn(self):
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        try:
            yield c
            c.commit()
        finally:
            c.close()

    # ---- teams ----
    def create_team(self, name: str, school: str = "", contact: str = "") -> tuple[int, str]:
        token = secrets.token_urlsafe(24)
        with self.conn() as c:
            cur = c.execute("INSERT INTO teams(name, school, contact, token_hash, created_at) VALUES (?,?,?,?,?)",
                            (name, school, contact, hash_token(token), time.time()))
            return cur.lastrowid, token

    def team_by_token(self, token: str):
        with self.conn() as c:
            return c.execute("SELECT * FROM teams WHERE token_hash=? AND disabled=0",
                             (hash_token(token),)).fetchone()

    def team(self, team_id: int):
        with self.conn() as c:
            return c.execute("SELECT * FROM teams WHERE id=?", (team_id,)).fetchone()

    def teams(self):
        with self.conn() as c:
            return c.execute("SELECT * FROM teams ORDER BY id").fetchall()

    # ---- submissions ----
    def add_submission(self, team_id: int, sha256: str) -> int:
        with self.conn() as c:
            cur = c.execute("INSERT INTO submissions(team_id, created_at, status, sha256) VALUES (?,?,?,?)",
                            (team_id, time.time(), "pending", sha256))
            return cur.lastrowid

    def update_submission(self, sub_id: int, **fields):
        if "report" in fields and not isinstance(fields["report"], str):
            fields["report"] = json.dumps(fields["report"])
        cols = ", ".join(f"{k}=?" for k in fields)
        with self.conn() as c:
            c.execute(f"UPDATE submissions SET {cols} WHERE id=?", (*fields.values(), sub_id))

    def activate_submission(self, sub_id: int):
        with self.conn() as c:
            row = c.execute("SELECT team_id FROM submissions WHERE id=?", (sub_id,)).fetchone()
            c.execute("UPDATE submissions SET status='replaced' WHERE team_id=? AND status='active'", (row[0],))
            c.execute("UPDATE submissions SET status='active' WHERE id=?", (sub_id,))

    def submission(self, sub_id: int):
        with self.conn() as c:
            return c.execute("SELECT * FROM submissions WHERE id=?", (sub_id,)).fetchone()

    def submissions_for(self, team_id: int):
        with self.conn() as c:
            return c.execute("SELECT * FROM submissions WHERE team_id=? ORDER BY id DESC", (team_id,)).fetchall()

    def last_submission_time(self, team_id: int) -> float:
        with self.conn() as c:
            r = c.execute("SELECT MAX(created_at) FROM submissions WHERE team_id=?", (team_id,)).fetchone()
            return r[0] or 0.0

    def pending_submissions(self):
        with self.conn() as c:
            return c.execute("SELECT * FROM submissions WHERE status='pending' ORDER BY id").fetchall()

    def active_submissions(self):
        with self.conn() as c:
            return c.execute(
                "SELECT s.*, t.name AS team_name FROM submissions s JOIN teams t ON t.id=s.team_id "
                "WHERE s.status='active' AND t.disabled=0 ORDER BY s.team_id").fetchall()

    # ---- nights / matches / results ----
    def start_night(self, label: str, seed: int, settings: dict) -> int:
        with self.conn() as c:
            cur = c.execute("INSERT INTO nights(label, seed, started_at, status, settings) VALUES (?,?,?,?,?)",
                            (label, seed, time.time(), "running", json.dumps(settings)))
            return cur.lastrowid

    def finish_night(self, night_id: int, status: str = "done"):
        with self.conn() as c:
            c.execute("UPDATE nights SET finished_at=?, status=? WHERE id=?", (time.time(), status, night_id))

    def nights(self, label: str | None = None):
        with self.conn() as c:
            if label:
                return c.execute("SELECT * FROM nights WHERE label=? ORDER BY id", (label,)).fetchall()
            return c.execute("SELECT * FROM nights ORDER BY id").fetchall()

    def save_match(self, night_id: int, rnd: int, table_no: int, result: dict, log_dir: str,
                   error: str = "") -> int:
        with self.conn() as c:
            cur = c.execute(
                "INSERT INTO matches(night_id, round, table_no, seed, seconds, log_dir, error) VALUES (?,?,?,?,?,?,?)",
                (night_id, rnd, table_no, result.get("seed"), result.get("seconds"), log_dir, error))
            mid = cur.lastrowid
            for slot, b in enumerate(result.get("bots", [])):
                if not b["scored"]:
                    continue
                st = b["stats"]
                c.execute(
                    "INSERT INTO results(match_id, night_id, submission_id, team_id, seat_slot, hands, chips, groups,"
                    " group_sum, group_sumsq, vpip, pfr, timeouts, invalid, crashes, benched)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (mid, night_id, b["submission_id"], b.get("team_id"), slot, b["hands"], b["chips"], b["groups"],
                     b["group_sum"], b["group_sumsq"], b["vpip"], b["pfr"], st.get("timeouts", 0),
                     st.get("invalid", 0), st.get("crashes", 0), b["benched"]))
            return mid

    def results_for_nights(self, night_ids: list[int]):
        if not night_ids:
            return []
        q = ",".join("?" * len(night_ids))
        with self.conn() as c:
            return c.execute(
                f"SELECT r.*, t.name AS team_name, t.school AS school FROM results r JOIN teams t ON t.id=r.team_id "
                f"WHERE r.night_id IN ({q})", night_ids).fetchall()

    def matches_for_team(self, team_id: int, limit: int = 50):
        with self.conn() as c:
            return c.execute(
                "SELECT m.*, r.seat_slot, r.chips, r.hands, r.timeouts, r.invalid, r.crashes, r.benched, n.label "
                "FROM results r JOIN matches m ON m.id=r.match_id JOIN nights n ON n.id=m.night_id "
                "WHERE r.team_id=? ORDER BY m.id DESC LIMIT ?", (team_id, limit)).fetchall()
