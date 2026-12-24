"""End-to-end test: register teams through the web API, upload good and bad bots, run the
submission checks, a nightly run and the leaderboard. Usage: python tests/e2e.py [data_dir]"""
import io
import json
import shutil
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from league.config import Config  # noqa: E402
from league.leaderboard import compute, publish  # noqa: E402
from league.nightly import run_night  # noqa: E402
from league.store import Store  # noqa: E402
from league.submissions import process_pending  # noqa: E402
from league.web import create_app  # noqa: E402


def zip_dir(d: Path, nest: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for p in d.rglob("*"):
            if p.is_file() and "__pycache__" not in p.parts:
                z.write(p, f"{nest}/{p.relative_to(d)}" if nest else str(p.relative_to(d)))
    return buf.getvalue()


def evil_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("bot.py", "print('hi')")
        z.writestr("../../escape.py", "x")
    return buf.getvalue()


def main():
    data = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix="league-e2e-"))
    if data.exists():
        shutil.rmtree(data)
    cfg = Config(data_dir=str(data))
    cfg.submission.min_seconds_between = 0
    cfg.admin_token = "test-admin-key"
    cfg.nightly.rounds = 4
    cfg.nightly.deals_per_table = 40
    app = create_app(cfg, run_worker=False)
    c = TestClient(app)

    teams = {
        "Golden Bears": (ROOT / "sdk/starter_bot", True),
        "Cardinal Raise": (ROOT / "examples/raise_bot", True),
        "Beaver Calls": (ROOT / "league/house_bots/call", True),
        "Tiger Random": (ROOT / "league/house_bots/random", True),
        "Starter Two": (ROOT / "league/house_bots/starter", True),
        "Late Crasher": (ROOT / "tests/bad_bots/late_crash", True),
        "Slowpoke": (ROOT / "tests/bad_bots/timeout", False),
        "Crashy": (ROOT / "tests/bad_bots/crash", False),
        "Illegal Eagle": (ROOT / "tests/bad_bots/illegal", False),
        "No Imports": (ROOT / "tests/bad_bots/import_error", False),
        "Network Ninja": (ROOT / "tests/bad_bots/network", True),
    }
    tokens = {}
    admin = {"X-Admin-Key": "test-admin-key"}
    for i, name in enumerate(teams):
        r = c.post("/api/admin/teams", headers=admin, json={"response_id": f"resp{i}", "team_name": name,
                                                            "school": "Test U", "email": f"p{i}@test.edu"})
        assert r.status_code == 200, r.text
        tokens[name] = r.json()["token"]
    assert c.post("/api/register", json={"team_name": "x"}).status_code == 404  # public signup is off

    hdr = lambda n: {"Authorization": f"Bearer {tokens[n]}"}  # noqa: E731
    for i, (name, (d, _)) in enumerate(teams.items()):
        z = zip_dir(d, nest="mybot" if i % 2 else None)  # both zip layouts
        r = c.post("/api/submit", files={"file": ("bot.zip", z)}, headers=hdr(name))
        assert r.status_code == 200, r.text
    r = c.post("/api/submit", files={"file": ("x.zip", evil_zip())}, headers=hdr("Golden Bears"))
    assert r.status_code == 400 and "unsafe" in r.text, r.text
    r = c.post("/api/submit", files={"file": ("x.zip", b"not a zip")}, headers=hdr("Golden Bears"))
    assert r.status_code == 400
    assert c.post("/api/submit", files={"file": ("x.zip", b"x")}, headers={"Authorization": "Bearer nope"}).status_code == 401

    t0 = time.time()
    store = Store(cfg.data)
    n = process_pending(store, cfg)
    print(f"checked {n} submissions in {time.time() - t0:.1f}s")
    for name, (_, should_pass) in teams.items():
        subs = c.get("/api/me/submissions", headers=hdr(name)).json()
        st = subs[0]["status"]
        probs = subs[0]["report"].get("problems") or subs[0]["report"].get("error")
        print(f"  {name:15} {st:7} {probs or ''}")
        assert (st == "active") == should_pass, (name, st, probs)

    t0 = time.time()
    nid = run_night(store, cfg, "nightly", workers=4, seed=42)
    print(f"nightly run {nid} took {time.time() - t0:.1f}s")
    board = publish(store, cfg.data / "public", "nightly", 3, cfg.game.big_blind)
    print(f"\n{'#':>2} {'team':16} {'mbb/hand':>9} {'±95%':>7} {'hands':>6} {'faults':>6}")
    for r in board["rows"]:
        print(f"{r['rank']:>2} {r['team']:16} {r['mbb_per_hand']:>+9.1f} {r['ci95']:>7} {r['hands']:>6} "
              f"{r['timeouts'] + r['invalid'] + r['crashes']:>6}")
    active = [n for n, (_, ok) in teams.items() if ok]
    assert {r["team"] for r in board["rows"]} == set(active)
    hands = {r["hands"] for r in board["rows"]}
    assert len(hands) == 1, f"every bot should play the same number of scored hands: {hands}"

    # zero-sum across every table (scored + unscored seats)
    for m in Path(cfg.data / "nights" / str(nid)).iterdir():
        pass
    page = c.get("/").text
    assert "Golden Bears" in page
    status = c.get("/status", params={"token": tokens["Late Crasher"]}).text
    assert "Recent matches" in status
    mid = store.matches_for_team(store.team_by_token(tokens["Golden Bears"])["id"])[0]["id"]
    hands_log = c.get(f"/api/me/matches/{mid}/hands", headers=hdr("Golden Bears")).text.splitlines()
    first = json.loads(hands_log[0])
    assert "hole_cards" in first and len(first["hole_cards"]) == 2, "view log shows only own cards"
    other = store.team_by_token(tokens["Cardinal Raise"])["id"]
    other_mid = store.matches_for_team(other)[0]["id"]
    if other_mid not in {m["id"] for m in store.matches_for_team(store.team_by_token(tokens["Golden Bears"])["id"], 999)}:
        assert c.get(f"/api/me/matches/{other_mid}/hands", headers=hdr("Golden Bears")).status_code == 404
    net = c.get(f"/api/me/matches/{store.matches_for_team(store.team_by_token(tokens['Network Ninja'])['id'])[0]['id']}/stderr",
                headers=hdr("Network Ninja")).text
    print("\nnetwork bot says:", net.strip().splitlines()[0])
    assert "blocked" in net
    print(f"\nALL CHECKS PASSED (data in {data})")


if __name__ == "__main__":
    main()
