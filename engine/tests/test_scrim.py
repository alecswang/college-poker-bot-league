"""Scrims on demand: League Bot asks the web app to play two teams' bots right away."""
import os
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))
from fake_league import fake_league  # noqa: E402

from league.config import Config  # noqa: E402
from league.web import create_app  # noqa: E402

HOUSE = Path(__file__).resolve().parents[1] / "league" / "house_bots"


def _setup(tmp_path, monkeypatch):
    store, ids = fake_league(tmp_path, teams=3, nights=1)
    for i, (tid, kind) in enumerate(zip(ids[:2], ("starter", "call"))):
        d = tmp_path / f"sub{i}"
        d.mkdir()
        os.symlink(HOUSE / kind, d / "bot")
        with store.conn() as c:
            c.execute("INSERT INTO submissions(team_id, created_at, status, path) VALUES (?,?,?,?)",
                      (tid, time.time(), "active", str(d)))
    cfg = Config()
    cfg.data_dir = str(tmp_path)
    cfg.sandbox.mode = "local"
    import league.scrim as sc
    monkeypatch.setattr(sc.Scrims, "quiet_now", lambda self: False)
    app = create_app(cfg, run_worker=False)
    key = (tmp_path / "scrim.key").read_text().strip()
    return store, ids, TestClient(app), key


def test_scrim_needs_the_bot_key_and_plays_a_table(tmp_path, monkeypatch):
    store, ids, c, key = _setup(tmp_path, monkeypatch)
    assert oct((tmp_path / "scrim.key").stat().st_mode & 0o777) == "0o600"
    assert c.post("/api/scrim", json={"team": "Team 0", "opponent": "Team 1"}).status_code == 404
    h = {"x-scrim-key": key}
    assert c.post("/api/scrim", json={"team": "Team 0", "opponent": "Team 2"}, headers=h).json()["error"].endswith("no bot uploaded yet.")
    assert "different" in c.post("/api/scrim", json={"team": "team 0", "opponent": "Team 0"}, headers=h).json()["error"]
    job = c.post("/api/scrim", json={"team": "Team 0", "opponent": "Team 1", "by": "tester"}, headers=h).json()
    assert job["status"] in ("queued", "running") and job["a"]["team"] == "Team 0"
    for _ in range(240):
        j = c.get(f"/api/scrim/{job['id']}", headers=h).json()
        if j["status"] in ("done", "failed"):
            break
        time.sleep(0.5)
    assert j["status"] == "done", j
    r = j["result"]
    assert r["hands"] > 0 and abs(r["a_mbb"] + r["b_mbb"]) < 1.0 and r["winner"] in ("Team 0", "Team 1", "")


def test_night_highlights_and_hand_replay(tmp_path, monkeypatch):
    """Play one real 6-seat table as a finished night, then read its highlights and a replay page."""
    from league.match import Entry, run_table
    store, ids, c, key = _setup(tmp_path, monkeypatch)
    cfg = Config()
    cfg.data_dir = str(tmp_path)
    cfg.sandbox.mode = "local"
    entries = [Entry(f"team{ids[i % 2]}" + ("" if i < 2 else f"~copy{i}"), str(HOUSE / ("starter" if i % 2 == 0 else "call")),
                     scored=i < 2, submission_id=None, team_id=ids[i % 2]) for i in range(6)]
    nid = store.start_night("nightly", 9, {})
    d = tmp_path / "nights" / str(nid) / "r00_t00"
    res = run_table(cfg, entries, 10, 7, d)
    store.save_match(nid, 0, 0, res, str(d))
    store.finish_night(nid, "done")
    h = c.get(f"/api/night/{nid}/highlights").json()
    assert h["night"] == nid and len(h["hands"]) == 1 and h["hands"][0]["url"].startswith(f"/hand/{nid}/r00_t00/")
    assert "climbers" in h and "fallers" in h
    r = c.get(h["hands"][0]["url"])
    assert r.status_code == 200 and "Hand replay" in r.text and "Team 0" in r.text and "bb" in r.text
    assert c.get(f"/hand/{nid}/r00_t00/99999").status_code == 404
    assert c.get(f"/hand/{nid}/../../etc/1").status_code == 404
