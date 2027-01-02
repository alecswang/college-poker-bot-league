"""Scrims on demand: two teams' current bots play one short table right away (Discord /scrim).

One scrim runs at a time, with a short queue, and none start near the nightly run, so a scrim can
never slow the real games. Each team fills 3 of the 6 seats (copies of its bot), and duplicate seat
rotation still applies, so card luck cancels out the same way it does at night.
Scrims are practice: nothing here touches the leaderboard or the finals.
"""
from __future__ import annotations

import logging
import os
import re
import secrets
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import Config
from .match import Entry, mbb_per_hand, run_table
from .store import Store

log = logging.getLogger("league.scrim")
PT = ZoneInfo("America/Los_Angeles")
QUEUE_MAX = 3
KEEP = 50            # finished scrims kept in memory
QUIET = (1.5, 5.0)   # PT hours with no scrims: the nightly run starts at 2 AM


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def key_path(cfg: Config) -> Path:
    return Path(cfg.data_dir) / "scrim.key"


def ensure_key(cfg: Config) -> str:
    """Shared secret between the web app and League Bot (both run as the league user). Made once,
    readable only by that user, never shown to anyone."""
    p = key_path(cfg)
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_urlsafe(32))
    return p.read_text().strip()


class Scrims:
    def __init__(self, store: Store, cfg: Config, deals: int = 100):
        self.store, self.cfg, self.deals = store, cfg, deals
        self.jobs: dict[str, dict] = {}
        self.order: deque[str] = deque()
        self.queue: deque[str] = deque()
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.thread: threading.Thread | None = None

    # ---------- lookups ----------
    def find(self, name: str):
        """(team row, active submission row) for a team name, exact match first, then a unique partial one."""
        subs = {s["team_id"]: s for s in self.store.active_submissions()}
        teams = [t for t in self.store.teams() if not t["disabled"]]
        n = _norm(name)
        if not n:
            return None, None
        hit = [t for t in teams if _norm(t["name"]) == n] or [t for t in teams if n in _norm(t["name"])]
        if len(hit) != 1:
            return (None, None) if not hit else ("many", None)
        t = hit[0]
        return t, subs.get(t["id"])

    def quiet_now(self) -> bool:
        now = datetime.now(PT)
        h = now.hour + now.minute / 60
        if QUIET[0] <= h < QUIET[1]:
            return True
        return any(n["status"] == "running" for n in self.store.nights()[-2:])

    # ---------- queue ----------
    def submit(self, team: str, opponent: str, by: str = "") -> tuple[dict | None, str]:
        a, sa = self.find(team)
        b, sb = self.find(opponent)
        for t, s, nm in ((a, sa, team), (b, sb, opponent)):
            if t == "many":
                return None, f'More than one team matches "{nm}". Type more of the name.'
            if t is None:
                return None, f'No team called "{nm}".'
            if s is None:
                return None, f"{t['name']} has no bot uploaded yet."
        if a["id"] == b["id"]:
            return None, "Pick two different teams."
        if self.quiet_now():
            return None, "Scrims are paused around the nightly run (1:30 to 5 AM PT). Try again after 5 AM PT."
        with self.lock:
            if len(self.queue) >= QUEUE_MAX:
                return None, "A few scrims are already waiting. Try again in a few minutes."
            jid = secrets.token_hex(6)
            job = {"id": jid, "status": "queued", "by": by[:60], "created": time.time(),
                   "a": {"team_id": a["id"], "team": a["name"], "sub": sa["id"], "path": sa["path"]},
                   "b": {"team_id": b["id"], "team": b["name"], "sub": sb["id"], "path": sb["path"]},
                   "ahead": len(self.queue) + (1 if any(j["status"] == "running" for j in self.jobs.values()) else 0)}
            self.jobs[jid] = job
            self.order.append(jid)
            self.queue.append(jid)
            while len(self.order) > KEEP:
                old = self.order.popleft()
                if self.jobs.get(old, {}).get("status") in ("done", "failed"):
                    self.jobs.pop(old, None)
        self.start()
        self.wake.set()
        return self.public(job), ""

    def get(self, jid: str) -> dict | None:
        j = self.jobs.get(jid)
        return self.public(j) if j else None

    @staticmethod
    def public(j: dict) -> dict:
        out = {k: j[k] for k in ("id", "status", "created", "ahead") if k in j}
        out["a"] = {"team": j["a"]["team"], "team_id": j["a"]["team_id"]}
        out["b"] = {"team": j["b"]["team"], "team_id": j["b"]["team_id"]}
        for k in ("result", "error", "finished"):
            if k in j:
                out[k] = j[k]
        return out

    # ---------- worker ----------
    def start(self):
        if self.thread is None or not self.thread.is_alive():
            self.thread = threading.Thread(target=self._loop, daemon=True, name="scrims")
            self.thread.start()

    def _loop(self):
        while True:
            with self.lock:
                jid = self.queue.popleft() if self.queue else None
            if jid is None:
                self.wake.wait(60)
                self.wake.clear()
                continue
            job = self.jobs.get(jid)
            if not job:
                continue
            job["status"] = "running"
            try:
                job["result"] = self._play(job)
                job["status"] = "done"
            except Exception as e:
                log.exception("scrim %s failed", jid)
                job["status"], job["error"] = "failed", str(e)[:200]
            job["finished"] = time.time()

    def _play(self, job: dict) -> dict:
        from .sandbox import healthy
        ok, why = healthy(self.cfg)
        if not ok:
            raise RuntimeError("the bot sandbox isn't ready right now")
        n = self.cfg.game.players
        a, b = job["a"], job["b"]
        entries = []
        for k in range(n):
            side = a if k % 2 == 0 else b
            entries.append(Entry(f"team{side['team_id']}~s{k}", str(Path(side["path"]) / "bot"),
                                 scored=True, submission_id=side["sub"], team_id=side["team_id"]))
        res = run_table(self.cfg, entries, self.deals, secrets.randbits(63),
                        Path(self.cfg.data_dir) / "scrims" / job["id"])
        tot = {a["team_id"]: [0, 0], b["team_id"]: [0, 0]}
        faults = set()
        for r in res["bots"]:
            t = tot[r["team_id"]]
            t[0] += r["chips"]
            t[1] += r["hands"]
            if r.get("benched"):
                faults.add(r["team_id"])
        bb = self.cfg.game.big_blind
        sa = mbb_per_hand(tot[a["team_id"]][0], tot[a["team_id"]][1], bb)
        sb = mbb_per_hand(tot[b["team_id"]][0], tot[b["team_id"]][1], bb)
        return {"a_mbb": round(sa, 1), "b_mbb": round(sb, 1), "hands": res["hands"],
                "seconds": res["seconds"],
                "winner": a["team"] if sa > sb else b["team"] if sb > sa else "",
                "faults": [t["team"] for t in (a, b) if t["team_id"] in faults]}
