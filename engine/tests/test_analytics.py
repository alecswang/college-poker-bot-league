"""Cookieless traffic counting: python -m pytest tests/test_analytics.py -q"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import league.mailer as mailer  # noqa: E402
from league.config import Config  # noqa: E402
from league.web import create_app  # noqa: E402

UA = {"user-agent": "Mozilla/5.0 (Macintosh) Safari/605"}
GOOD = {"team_name": "Golden Bears", "full_name": "Ann Lee", "email": "ann@berkeley.edu", "school": "UC Berkeley",
        "linkedin": "https://www.linkedin.com/in/annlee", "links": "", "teammate_name": "", "teammate_email": "",
        "teammate_school": "", "teammate_linkedin": "", "teammate_links": ""}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(mailer, "send", lambda *a, **k: None)
    cfg = Config(data_dir=str(tmp_path))
    cfg.mail.host = "smtp.example.com"
    cfg.admin_token = "k" * 32
    cfg.public_registration = True
    cfg.submission.closes_at = "2099-01-01T00:00:00-08:00"
    return TestClient(create_app(cfg, run_worker=False)), cfg


def beacon(c, path="/", q="", ref="", ua=UA):
    body = json.dumps({"h": "pokerbotleague.com", "p": path, "q": q, "r": ref})
    return c.post("/api/hit", content=body, headers={**ua, "content-type": "text/plain",
                                                       "origin": "https://pokerbotleague.com"})


def test_funnel_by_source_and_no_cookies(env):
    c, cfg = env
    r = beacon(c, "/", "?utm_source=linkedin&utm_campaign=launch")
    assert r.status_code == 204 and "set-cookie" not in r.headers
    assert r.headers["access-control-allow-origin"] == "https://pokerbotleague.com"
    beacon(c, "/kit/")
    assert "set-cookie" not in c.get("/register", headers=UA).headers
    r = c.post("/register", data=GOOD, headers={**UA, "referer": "https://league.pokerbotleague.com/register"})
    assert "You're in" in r.text
    # a second person from Discord who only looks
    other = {"user-agent": "Mozilla/5.0 (iPhone) Mobile"}
    beacon(c, "/", "?utm_source=discord", ua=other)
    # crawlers are ignored
    beacon(c, "/", ua={"user-agent": "LinkedInBot/1.0"})
    an = c.app.state.analytics
    s = an.summary(7)
    funnel = {f[0]: f[1:] for f in s["funnel"]}
    assert funnel["linkedin"] == [1, 1, 1, 0]
    assert funnel["discord"] == [1, 0, 0, 0]
    assert s["signups"][0]["team"] == "Golden Bears" and s["signups"][0]["source"] == "linkedin"
    assert s["per_day"][0]["visitors"] == 2 and s["per_day"][0]["signups"] == 1
    with an.store.conn() as db:
        cols = [r[1] for r in db.execute("PRAGMA table_info(hits)")]
    assert "ip" not in cols


def test_stats_page_needs_admin_key(env):
    c, cfg = env
    beacon(c, "/")
    assert "Admin key" in c.get("/stats").text
    assert "That key is wrong" in c.post("/stats", data={"key": "nope"}).text
    r = c.post("/stats", data={"key": cfg.admin_token, "days": 7})
    assert "Funnel by source" in r.text and r.headers["cache-control"] == "no-store"


def test_garbage_beacon_is_ignored(env):
    c, _ = env
    assert c.post("/api/hit", content=b"not json", headers=UA).status_code == 204
    assert c.post("/api/hit", content=json.dumps({"h": "evil.com", "p": "/"}), headers=UA).status_code == 204
    assert c.app.state.analytics.summary(1)["per_day"] == []


def test_signup_notice_goes_to_organizer(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(mailer, "send", lambda cfg, to, subject, text, html, cc=None: sent.append((to, subject, text)))
    cfg = Config(data_dir=str(tmp_path))
    cfg.mail.host = "smtp.example.com"
    cfg.notify_email = "organizer@example.edu"
    cfg.public_registration = True
    cfg.submission.closes_at = "2099-01-01T00:00:00-08:00"
    c = TestClient(create_app(cfg, run_worker=False))
    beacon(c, "/", "?utm_source=linkedin")
    c.post("/register", data=GOOD, headers=UA)
    notes = [s for s in sent if s[0] == "organizer@example.edu"]
    assert len(notes) == 1 and notes[0][1] == "New league signup: Golden Bears"
    assert "Source: linkedin" in notes[0][2] and "Teams so far: 1" in notes[0][2]
    assert not any(len(w) == 32 for w in notes[0][2].split())  # no token in the notice


def test_schools_endpoint_names_only(env):
    c, cfg = env
    c.post("/register", data=GOOD, headers=UA)
    c.post("/register", data={**GOOD, "team_name": "Cardinal", "email": "x@stanford.edu", "school": "stanford uni",
                                  "linkedin": "linkedin.com/in/cardinal"},
           headers=UA)
    r = c.get("/api/schools", headers={"origin": "https://pokerbotleague.com"})
    assert r.headers["access-control-allow-origin"] == "https://pokerbotleague.com"
    assert r.json() == {"schools": [{"name": "Stanford", "teams": 1}, {"name": "UC Berkeley", "teams": 1}]}
    assert "@" not in r.text
