"""Signup page on the league site: python -m pytest tests/test_signup.py -q"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import league.mailer as mailer  # noqa: E402
from league.config import Config  # noqa: E402
from league.web import create_app  # noqa: E402

GOOD = {"team_name": "Golden Bears", "full_name": "Ann Lee", "email": "ann@berkeley.edu", "school": "UC Berkeley",
        "linkedin": "https://www.linkedin.com/in/annlee", "links": "github.com/ann",
        "teammate_name": "Bo Chen", "teammate_email": "bo@mit.edu", "teammate_school": "MIT",
        "teammate_linkedin": "linkedin.com/in/bochen", "teammate_links": ""}


@pytest.fixture
def env(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(mailer, "send", lambda cfg, to, subject, text, html, cc=None: sent.append((to, cc, subject, text)))
    cfg = Config(data_dir=str(tmp_path))
    cfg.mail.host = "smtp.example.com"
    cfg.submission.closes_at = "2099-01-01T00:00:00-08:00"
    return TestClient(create_app(cfg, run_worker=False)), sent, cfg


def token_of(sent_item):
    return re.search(r"(?<![A-Za-z0-9_-])([A-Za-z0-9_-]{32})(?![A-Za-z0-9_-])", sent_item[3]).group(1)


def test_signup_shows_and_emails_token(env):
    c, sent, _ = env
    r = c.post("/register", data=GOOD)
    assert r.status_code == 200 and "You're in, Golden Bears" in r.text and "Save it now" in r.text
    tok = token_of(sent[0])
    assert f'<code id="tok">{tok}</code>' in r.text and "also emailed it" in r.text
    assert r.headers["cache-control"] == "no-store"
    assert sent[0][0] == "ann@berkeley.edu" and sent[0][1] == ["bo@mit.edu"]
    assert c.get("/api/me/submissions", headers={"Authorization": f"Bearer {tok}"}).status_code == 200


def test_school_email_required(env):
    c, sent, _ = env
    r = c.post("/register", data=dict(GOOD, email="ann@gmail.com"))
    assert "school email" in r.text and "league@pokerbotleague.com" in r.text and not sent
    r = c.post("/register", data=dict(GOOD, teammate_email="bo@yahoo.com"))
    assert "teammate needs to use their school email" in r.text and not sent
    from league.signup import is_school_email
    for ok in ["a@berkeley.edu", "a@cs.stanford.edu", "a@ox.ac.uk", "a@student.unsw.edu.au", "a@mail.utoronto.ca",
               "a@pku.edu.cn", "a@u-tokyo.ac.jp", "a@ethz.ch"]:
        assert is_school_email(ok), ok
    for bad in ["a@gmail.com", "a@edu.com", "a@education.org", "a@berkeley.edu.evil.com", "a@ac.com", "nope"]:
        assert not is_school_email(bad), bad
    assert is_school_email("a@college.example", extra=["college.example"])


def test_duplicate_team_name_and_email_are_rejected(env):
    c, sent, _ = env
    c.post("/register", data=GOOD)
    r = c.post("/register", data=dict(GOOD, team_name="golden  bears", email="z@x.edu", teammate_email="q@x.edu"))
    assert "is taken" in r.text and len(sent) == 1
    r = c.post("/register", data=dict(GOOD, team_name="Other", email="BO@mit.edu", teammate_name="", teammate_email="",
                                      teammate_school="", teammate_linkedin=""))
    assert "already on the team" in r.text and "Golden Bears" in r.text
    assert c.get("/api/team-name", params={"name": "GOLDEN BEARS"}).json()["available"] is False
    assert c.get("/api/team-name", params={"name": "New Name"}).json()["available"] is True


def test_validation_keeps_answers(env):
    c, sent, _ = env
    r = c.post("/register", data=dict(GOOD, email="not-an-email", linkedin="twitter.com/x"))
    assert "email doesn" in r.text and "LinkedIn" in r.text and 'value="Golden Bears"' in r.text and not sent


def test_honeypot_and_rate_limit(env):
    c, sent, _ = env
    r = c.post("/register", data=dict(GOOD, website="spam.example"))
    assert "Thanks" in r.text and not sent
    for i in range(5):
        c.post("/register", data=dict(GOOD, team_name=f"T{i}", email=f"a{i}@x.edu", teammate_name="", teammate_email="",
                                      teammate_school="", teammate_linkedin=""))
    r = c.post("/register", data=dict(GOOD, team_name="T9", email="a9@x.edu", teammate_name="", teammate_email="",
                                      teammate_school="", teammate_linkedin=""))
    assert "Too many signups" in r.text


def test_lost_token_rotates_and_emails(env):
    c, sent, _ = env
    c.post("/register", data=GOOD)
    old = token_of(sent[0])
    r = c.post("/lost-token", data={"email": "ann@berkeley.edu"})
    assert "Check your email" in r.text and sent[-1][2].startswith("New upload token")
    assert c.get("/api/me/submissions", headers={"Authorization": f"Bearer {old}"}).status_code == 401
    n = len(sent)
    c.post("/lost-token", data={"email": "ann@berkeley.edu"})  # second ask within 10 minutes: no email
    c.post("/lost-token", data={"email": "nobody@x.edu"})       # unknown email: same answer, no email
    assert len(sent) == n


def test_closed(env):
    c, sent, cfg = env
    cfg.submission.closes_at = "2020-01-01T00:00:00-08:00"
    assert "closed" in c.get("/register").text
    assert c.post("/register", data=GOOD).status_code == 403


def test_without_mail_shows_token_and_says_so(env):
    c, sent, cfg = env
    cfg.mail.host = ""
    r = c.post("/register", data=GOOD)
    assert "couldn't email it" in r.text and "/lost-token" in r.text and not sent
    assert re.search(r'<code id="tok">[A-Za-z0-9_-]{32}</code>', r.text)


def test_daily_upload_cap(env):
    import io
    import zipfile
    from league.store import Store
    from league.submissions import SubmissionError, accept
    c, sent, cfg = env
    cfg.submission.min_seconds_between = 0
    cfg.submission.max_per_day = 2
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("bot.py", "print('hi')\n")
    store = Store(cfg.data)
    team_id, _ = store.create_team("Cap Team", "", "cap@x.edu")
    accept(store, cfg, team_id, buf.getvalue())
    accept(store, cfg, team_id, buf.getvalue())
    with pytest.raises(SubmissionError, match="today's 2 uploads"):
        accept(store, cfg, team_id, buf.getvalue())


def test_teammate_needs_linkedin(env):
    c, sent, _ = env
    r = c.post("/register", data=dict(GOOD, teammate_linkedin=""))
    assert "teammate&#x27;s LinkedIn" in r.text or "teammate's LinkedIn" in r.text
    assert not sent


def test_token_command_emails_without_showing(env, tmp_path, capsys, monkeypatch):
    import json
    import league.cli as cli
    c, sent, cfg = env
    c.post("/register", data=GOOD)
    old = token_of(sent[0])
    conf = tmp_path / "c.json"
    conf.write_text(json.dumps({"data_dir": str(tmp_path), "mail": {"host": "smtp.example.com"}}))
    cli.main(["--config", str(conf), "token", "1", "--email"])
    out = capsys.readouterr().out
    new = token_of(sent[-1])
    assert "emailed to ann@berkeley.edu" in out and new != old and new not in out and old not in out


def test_same_person_blocked_across_subdomains_and_linkedin(env):
    c, sent, _ = env
    c.post("/register", data=dict(GOOD, email="mt1@maths.iitd.ac.in", school="IIT Delhi", teammate_name="",
                                  teammate_email="", teammate_school="", teammate_linkedin=""))
    assert len(sent) == 1
    solo = dict(teammate_name="", teammate_email="", teammate_school="", teammate_linkedin="")
    r = c.post("/register", data=dict(GOOD, **solo, team_name="Second", email="mt1@iitd.ac.in", school="IIT Delhi",
                                      linkedin="linkedin.com/in/someone-else"))
    assert "already on the team" in r.text and len(sent) == 1
    r = c.post("/register", data=dict(GOOD, **solo, team_name="Third", email="new@berkeley.edu",
                                      linkedin="https://linkedin.com/in/AnnLee/"))
    assert "already on the team" in r.text and len(sent) == 1
    r = c.post("/register", data=dict(GOOD, **solo, team_name="Fourth", email="mt1@cse.iitb.ac.in", school="IIT Bombay",
                                      linkedin="linkedin.com/in/other"))
    assert "You're in" in r.text and len(sent) == 2


def test_leave_link_stops_emails_then_withdraws(env):
    c, sent, cfg = env
    c.post("/register", data=GOOD)
    text = sent[0][3]
    link = re.search(r"(https://\S+/unsubscribe\?t=\d+&s=[0-9a-f]+)", text).group(1)
    path = link.split(".com", 1)[1]
    from league.store import Store
    store = Store(cfg.data)
    tid = store.teams()[0]["id"]
    # GET only shows the choice
    r = c.get(path)
    assert "Leave the league, Golden Bears?" in r.text and store.team(tid)["email_optout"] == 0
    # wrong signature does nothing
    r = c.post("/unsubscribe", data={"t": tid, "s": "0" * 24, "action": "withdraw"})
    assert "doesn't work" in r.text and store.team(tid)["disabled"] == 0
    q = dict(p.split("=") for p in path.split("?")[1].split("&"))
    r = c.post("/unsubscribe", data={**q, "action": "emails"})
    assert "won't get league emails" in r.text
    t = store.team(tid)
    assert t["email_optout"] == 1 and t["disabled"] == 0
    r = c.post("/unsubscribe", data={**q, "action": "withdraw"})
    assert "is withdrawn" in r.text and store.team(tid)["disabled"] == 1
    assert store.team_by_token(token_of(sent[0])) is None
    # the same person can sign up again after withdrawing
    r = c.post("/register", data=dict(GOOD, team_name="Golden Bears 2"))
    assert "You're in" in r.text


def test_one_click_unsubscribe(env):
    c, sent, cfg = env
    c.post("/register", data=GOOD)
    path = re.search(r"https://\S+?(/unsubscribe\?t=\d+&s=[0-9a-f]+)", sent[0][3]).group(1)
    r = c.post(path, data={"List-Unsubscribe": "One-Click"})
    from league.store import Store
    t = Store(cfg.data).teams()[0]
    assert r.status_code == 200 and t["email_optout"] == 1 and t["disabled"] == 0


def test_school_email_covers_universities_worldwide():
    from league.signup import is_school_email
    for ok in ["a@post.au.dk", "a@mail.polimi.it", "a@usp.br", "a@connect.hku.hk", "a@stud.uni-freiburg.de", "a@keio.jp"]:
        assert is_school_email(ok), ok
    for bad in ["a@gmail.com", "a@outlook.com", "a@example.com", "a@yahoo.co.uk"]:
        assert not is_school_email(bad), bad


def test_claim_link_shows_token_once(env):
    c, sent, cfg = env
    c.post("/register", data=GOOD)
    from league.store import Store
    store = Store(cfg.data)
    tid = store.teams()[0]["id"]
    old = token_of(sent[0])
    code = store.make_claim(tid, hours=1)
    r = c.get("/claim?c=" + code)
    assert "Show my token" in r.text and store.team_by_token(old) is not None  # GET changes nothing
    r = c.post("/claim", data={"c": code})
    new = re.search(r'id="tok">([^<]+)<', r.text).group(1)
    assert store.team_by_token(new)["id"] == tid and store.team_by_token(old) is None
    assert r.headers.get("cache-control") == "no-store"
    assert "expired or was already used" in c.post("/claim", data={"c": code}).text
    assert "expired or was already used" in c.get("/claim?c=nope").text
