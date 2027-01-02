"""SQLite storage: teams, submissions, nights, matches and per-bot results."""
from __future__ import annotations

import hashlib
import hmac
import os
import json
import re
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
CREATE TABLE IF NOT EXISTS claims (
  code_hash TEXT PRIMARY KEY, team_id INTEGER NOT NULL, expires_at REAL NOT NULL, used_at REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS emails (
  id INTEGER PRIMARY KEY, team_id INTEGER, to_addr TEXT, subject TEXT, status TEXT, error TEXT, at REAL
);
CREATE INDEX IF NOT EXISTS results_night ON results(night_id);
CREATE INDEX IF NOT EXISTS subs_team ON submissions(team_id);
"""


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()



_SECOND_LEVEL = {"ac", "edu", "co", "com", "org", "gov", "net", "res", "nic"}


def _base_domain(domain: str) -> str:
    """maths.iitd.ac.in -> iitd.ac.in, cs.cornell.edu -> cornell.edu."""
    parts = domain.lower().strip(".").split(".")
    if len(parts) >= 3 and parts[-2] in _SECOND_LEVEL and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def member_keys(member: dict) -> set[str]:
    """Keys that identify a person across teams: email (same name at any subdomain of the same school)
    and LinkedIn profile."""
    keys = set()
    email = (member.get("email") or "").strip().lower()
    if "@" in email:
        local, domain = email.rsplit("@", 1)
        keys.add("e:" + local.split("+")[0] + "@" + _base_domain(domain))
    m = re.search(r"linkedin\.com/(?:in|pub)/([^/?#\s]+)", (member.get("linkedin") or "").lower())
    if m:
        keys.add("l:" + m.group(1).rstrip("/"))
    return keys

class Store:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.data_dir / "league.sqlite3"
        with self.conn() as c:
            c.executescript(SCHEMA)
            cols = {r[1] for r in c.execute("PRAGMA table_info(teams)")}
            if "external_id" not in cols:  # added Dec 24: link a team to its signup form response
                c.execute("ALTER TABLE teams ADD COLUMN external_id TEXT DEFAULT ''")
                c.execute("ALTER TABLE teams ADD COLUMN members TEXT DEFAULT '[]'")
            if "exhibition" not in cols:  # added Dec 25: plays and shows on the board, but unranked and not in the finals
                c.execute("ALTER TABLE teams ADD COLUMN exhibition INTEGER DEFAULT 0")
            if "email_optout" not in cols:  # added Dec 28: team asked us to stop non-essential emails
                c.execute("ALTER TABLE teams ADD COLUMN email_optout INTEGER DEFAULT 0")
            ecols = {r[1] for r in c.execute("PRAGMA table_info(emails)")}
            if "msg_id" not in ecols:  # added Jan 2: match Brevo unsubscribe events to the email they came from
                c.execute("ALTER TABLE emails ADD COLUMN msg_id TEXT DEFAULT ''")
                c.execute("ALTER TABLE emails ADD COLUMN provider TEXT DEFAULT ''")
            if "no_finals" not in cols:  # added Dec 30: ranked as usual, but skipped by the finals cut (non-student teams)
                c.execute("ALTER TABLE teams ADD COLUMN no_finals INTEGER DEFAULT 0")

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

    def upsert_team_from_signup(self, external_id: str, name: str, school: str, contact: str,
                                members: list[dict]) -> dict:
        """Create (or re-issue) a team for one signup. Matching is by form response id, then by
        contact email, so a resubmitted or edited form never makes a second team. A taken team
        name gets a number added. Always returns a fresh token (the old one stops working)."""
        name = " ".join(name.split())[:40] or "Unnamed team"
        token = secrets.token_urlsafe(24)
        with self.conn() as c:
            row = None
            if external_id:
                row = c.execute("SELECT * FROM teams WHERE external_id=?", (external_id,)).fetchone()
            if row is None and contact:
                row = c.execute("SELECT * FROM teams WHERE lower(contact)=lower(?) ORDER BY id LIMIT 1",
                                (contact,)).fetchone()
            final = name
            k = 2
            while True:
                clash = c.execute("SELECT id FROM teams WHERE lower(name)=lower(?)", (final,)).fetchone()
                if clash is None or (row is not None and clash[0] == row["id"]):
                    break
                final = f"{name[:36]} {k}"
                k += 1
            if row is None:
                cur = c.execute(
                    "INSERT INTO teams(name, school, contact, token_hash, created_at, external_id, members)"
                    " VALUES (?,?,?,?,?,?,?)",
                    (final, school[:60], contact[:120], hash_token(token), time.time(), external_id,
                     json.dumps(members)))
                return {"team_id": cur.lastrowid, "team_name": final, "token": token, "existing": False}
            c.execute("UPDATE teams SET name=?, school=?, contact=?, token_hash=?, external_id=?, members=? WHERE id=?",
                      (final, school[:60], contact[:120], hash_token(token), external_id or row["external_id"],
                       json.dumps(members), row["id"]))
            return {"team_id": row["id"], "team_name": final, "token": token, "existing": True}

    def name_taken(self, name: str) -> bool:
        with self.conn() as c:
            return c.execute("SELECT 1 FROM teams WHERE lower(name)=lower(?)", (" ".join(name.split()),)).fetchone() is not None

    def team_by_contact(self, email: str):
        with self.conn() as c:
            return c.execute("SELECT * FROM teams WHERE lower(contact)=lower(?) ORDER BY id LIMIT 1", (email,)).fetchone()

    def register_team(self, name: str, school: str, contact: str, members: list[dict]) -> tuple[int, str]:
        """Public signup. Raises ValueError('name_taken' | 'already:<team name>')."""
        name = " ".join(name.split())
        token = secrets.token_urlsafe(24)
        with self.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            if c.execute("SELECT 1 FROM teams WHERE lower(name)=lower(?)", (name,)).fetchone():
                raise ValueError("name_taken")
            emails = [m["email"].lower() for m in members if m.get("email")]
            keys = set().union(*(member_keys(m) for m in members))
            for row in c.execute("SELECT name, contact, members FROM teams WHERE disabled=0"):
                others = json.loads(row[2] or "[]")
                taken = {row[1].lower()} | {m.get("email", "").lower() for m in others}
                taken_keys = member_keys({"email": row[1]}).union(*(member_keys(m) for m in others))
                if taken & set(emails) or keys & taken_keys:
                    raise ValueError("already:" + row[0])
            cur = c.execute(
                "INSERT INTO teams(name, school, contact, token_hash, created_at, external_id, members) VALUES (?,?,?,?,?,?,?)",
                (name, school[:60], contact[:120], hash_token(token), time.time(), "web", json.dumps(members)))
            return cur.lastrowid, token

    def log_email(self, team_id: int, to_addr: str, subject: str, status: str, error: str,
                  msg_id: str = "", provider: str = ""):
        with self.conn() as c:
            c.execute("INSERT INTO emails(team_id, to_addr, subject, status, error, at, msg_id, provider) "
                      "VALUES (?,?,?,?,?,?,?,?)",
                      (team_id, to_addr, subject, status, error, time.time(), msg_id, provider))

    def email_by_msg_id(self, to_addr: str, msg_id: str):
        """The sent email with this Message-ID to this address, if we sent one."""
        mid = (msg_id or "").strip().strip("<>").strip()
        if not mid:
            return None
        with self.conn() as c:
            return c.execute("SELECT * FROM emails WHERE status='sent' AND lower(to_addr)=lower(?) AND "
                             "(msg_id=? OR msg_id=?) ORDER BY id DESC LIMIT 1",
                             ((to_addr or "").strip(), mid, f"<{mid}>")).fetchone()

    def emails(self, limit: int = 200):
        with self.conn() as c:
            return c.execute("SELECT * FROM emails ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    def rotate_token(self, team_id: int) -> str:
        token = secrets.token_urlsafe(24)
        with self.conn() as c:
            c.execute("UPDATE teams SET token_hash=? WHERE id=?", (hash_token(token), team_id))
        return token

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

    def submissions_since(self, team_id: int, since: float) -> int:
        with self.conn() as c:
            return c.execute("SELECT COUNT(*) FROM submissions WHERE team_id=? AND created_at>=?",
                             (team_id, since)).fetchone()[0]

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

    def set_exhibition(self, team_id: int, on: bool = True) -> None:
        with self.conn() as c:
            c.execute("UPDATE teams SET exhibition=? WHERE id=?", (1 if on else 0, team_id))

    def set_no_finals(self, team_id: int, on: bool = True) -> None:
        with self.conn() as c:
            c.execute("UPDATE teams SET no_finals=? WHERE id=?", (1 if on else 0, team_id))

    def no_finals_ids(self) -> set[int]:
        with self.conn() as c:
            return {r[0] for r in c.execute("SELECT id FROM teams WHERE no_finals=1")}

    # ---- leaving: stop emails, or withdraw the team ----
    def _unsub_key(self) -> bytes:
        p = self.data_dir / "unsub.key"
        try:
            fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(secrets.token_bytes(32))
        except FileExistsError:
            pass
        return p.read_bytes()

    def unsub_sig(self, team_id: int) -> str:
        return hmac.new(self._unsub_key(), f"unsub:{int(team_id)}".encode(), hashlib.sha256).hexdigest()[:24]

    def check_unsub(self, team_id: int, sig: str) -> bool:
        return hmac.compare_digest(self.unsub_sig(team_id), (sig or "")[:64])

    def set_email_optout(self, team_id: int, on: bool = True) -> None:
        with self.conn() as c:
            c.execute("UPDATE teams SET email_optout=? WHERE id=?", (1 if on else 0, team_id))

    def withdraw(self, team_id: int) -> None:
        """Bot stops playing, team leaves the board and can't upload; emails stop too. Undo with reinstate()."""
        with self.conn() as c:
            c.execute("UPDATE teams SET disabled=1, email_optout=1 WHERE id=?", (team_id,))

    def reinstate(self, team_id: int) -> None:
        with self.conn() as c:
            c.execute("UPDATE teams SET disabled=0, email_optout=0 WHERE id=?", (team_id,))

    # ---- one-time claim links: a team opens it once to see a new token on screen (for schools whose
    # mail servers drop league email). The link holds a random code; only its hash is stored. ----
    def make_claim(self, team_id: int, hours: float = 48) -> str:
        code = secrets.token_urlsafe(24)
        with self.conn() as c:
            c.execute("INSERT INTO claims(code_hash, team_id, expires_at) VALUES (?,?,?)",
                      (hash_token(code), team_id, time.time() + hours * 3600))
        return code

    def claim_team(self, code: str):
        """The team a live, unused code belongs to, or None."""
        with self.conn() as c:
            r = c.execute("SELECT team_id FROM claims WHERE code_hash=? AND used_at=0 AND expires_at>?",
                          (hash_token(code or ""), time.time())).fetchone()
        return self.team(r[0]) if r else None

    def use_claim(self, code: str):
        """Mark the code used and give the team a new token. Returns (team, token) or None if not live."""
        with self.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            r = c.execute("SELECT team_id FROM claims WHERE code_hash=? AND used_at=0 AND expires_at>?",
                          (hash_token(code or ""), time.time())).fetchone()
            if not r:
                return None
            c.execute("UPDATE claims SET used_at=? WHERE code_hash=?", (time.time(), hash_token(code)))
            token = secrets.token_urlsafe(24)
            c.execute("UPDATE teams SET token_hash=? WHERE id=?", (hash_token(token), r[0]))
            team_id = r[0]
        return self.team(team_id), token

    def optouts(self):
        with self.conn() as c:
            return c.execute("SELECT * FROM teams WHERE disabled=1 OR email_optout=1 ORDER BY id").fetchall()

    def exhibition_ids(self) -> set[int]:
        with self.conn() as c:
            return {r[0] for r in c.execute("SELECT id FROM teams WHERE exhibition=1")}

    def results_for_nights(self, night_ids: list[int]):
        if not night_ids:
            return []
        q = ",".join("?" * len(night_ids))
        with self.conn() as c:
            return c.execute(
                f"SELECT r.*, t.name AS team_name, t.school AS school FROM results r JOIN teams t ON t.id=r.team_id "
                f"WHERE r.night_id IN ({q}) AND t.disabled=0", night_ids).fetchall()

    def matches_for_team(self, team_id: int, limit: int = 50):
        with self.conn() as c:
            return c.execute(
                "SELECT m.*, r.seat_slot, r.chips, r.hands, r.timeouts, r.invalid, r.crashes, r.benched, n.label "
                "FROM results r JOIN matches m ON m.id=r.match_id JOIN nights n ON n.id=m.night_id "
                "WHERE r.team_id=? ORDER BY m.id DESC LIMIT ?", (team_id, limit)).fetchall()
