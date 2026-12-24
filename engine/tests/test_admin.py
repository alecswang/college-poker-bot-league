"""Admin API used by the signup form script: python -m pytest tests/test_admin.py -q"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from league.config import Config  # noqa: E402
from league.web import create_app  # noqa: E402

KEY = {"X-Admin-Key": "k3y"}


def client(tmp_path, key="k3y"):
    cfg = Config(data_dir=str(tmp_path))
    cfg.admin_token = key
    return TestClient(create_app(cfg, run_worker=False))


def test_admin_creates_team_and_token_works(tmp_path):
    c = client(tmp_path)
    r = c.post("/api/admin/teams", headers=KEY, json={
        "response_id": "r1", "team_name": "Golden Bears", "name": "Ann Lee", "email": "ann@berkeley.edu",
        "school": "UC Berkeley", "teammate_name": "Bo", "teammate_email": "bo@mit.edu", "teammate_school": "MIT"})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["team_name"] == "Golden Bears" and not j["existing"]
    assert c.get("/api/me/submissions", headers={"Authorization": f"Bearer {j['token']}"}).status_code == 200
    teams = c.get("/api/admin/teams", headers=KEY).json()
    assert teams[0]["school"] == "MIT / UC Berkeley"


def test_resubmit_reissues_same_team_and_old_token_dies(tmp_path):
    c = client(tmp_path)
    a = c.post("/api/admin/teams", headers=KEY, json={"response_id": "r1", "team_name": "Aces", "email": "a@x.edu"}).json()
    b = c.post("/api/admin/teams", headers=KEY, json={"response_id": "r2", "team_name": "Aces v2", "email": "A@x.edu"}).json()
    assert b["existing"] and b["team_id"] == a["team_id"] and b["team_name"] == "Aces v2"
    assert c.get("/api/me/submissions", headers={"Authorization": f"Bearer {a['token']}"}).status_code == 401
    assert c.get("/api/me/submissions", headers={"Authorization": f"Bearer {b['token']}"}).status_code == 200


def test_taken_name_gets_a_number(tmp_path):
    c = client(tmp_path)
    c.post("/api/admin/teams", headers=KEY, json={"response_id": "r1", "team_name": "Aces", "email": "a@x.edu"})
    r = c.post("/api/admin/teams", headers=KEY, json={"response_id": "r2", "team_name": "aces", "email": "b@y.edu"}).json()
    assert r["team_name"] == "aces 2" and not r["existing"]


def test_admin_needs_key_and_public_register_is_off(tmp_path):
    c = client(tmp_path)
    assert c.post("/api/admin/teams", json={"team_name": "x", "email": "e@x"}).status_code == 401
    assert c.post("/api/admin/teams", headers={"X-Admin-Key": "nope"}, json={"team_name": "x", "email": "e"}).status_code == 401
    assert c.post("/api/register", json={"team_name": "x"}).status_code == 404
    assert "signup form" in c.get("/register").text
    c2 = client(tmp_path / "b", key="")
    assert c2.post("/api/admin/teams", headers=KEY, json={"team_name": "x", "email": "e"}).status_code == 404


def test_rotate_token(tmp_path):
    c = client(tmp_path)
    a = c.post("/api/admin/teams", headers=KEY, json={"response_id": "r1", "team_name": "Aces", "email": "a@x.edu"}).json()
    n = c.post(f"/api/admin/teams/{a['team_id']}/token", headers=KEY).json()
    assert n["token"] != a["token"]
    assert c.get("/api/me/submissions", headers={"Authorization": f"Bearer {n['token']}"}).status_code == 200
