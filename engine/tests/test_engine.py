"""Fast unit tests: python -m pytest tests/test_engine.py -q"""
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from league.config import Config, GameConfig  # noqa: E402
from league.game import _validate, make_deal, play_hand  # noqa: E402
from league.match import Entry, run_table  # noqa: E402

H = ROOT / "league" / "house_bots"


def test_random_hands_are_zero_sum_and_legal():
    rng = random.Random(3)
    for n in (2, 6, 9):
        cfg = GameConfig(players=n)

        def ask(seat, req):
            L = req["legal"]
            r = rng.random()
            if L["raise"] and r < 0.25:
                return {"action": "raise", "amount": rng.randint(L["raise"]["min"], L["raise"]["max"])}
            return {"action": "call"} if r < 0.6 else {"action": "fold"}

        for h in range(300):
            res = play_hand(make_deal(rng, n), cfg, ask, h)
            assert sum(res.payoffs) == 0
            assert all(p >= -cfg.starting_stack for p in res.payoffs)


def test_validate_rules():
    legal = {"fold": True, "check": False, "call": True, "raise": {"min": 200, "max": 10000}}
    assert _validate({"action": "raise", "amount": 199}, legal, 100)[0] is None
    assert _validate({"action": "raise", "amount": 200}, legal, 100) == ("raise", 200)
    assert _validate({"action": "check"}, legal, 100)[0] is None
    assert _validate({"action": "allin"}, legal, 100) == ("raise", 10000)
    assert _validate("junk", legal, 100)[0] is None
    nobet = {"fold": False, "check": True, "call": False, "raise": {"min": 100, "max": 10000}}
    assert _validate({"action": "fold"}, nobet, 0) == ("check", 0)   # folding with no bet = check
    assert _validate({"action": "call"}, nobet, 0) == ("check", 0)


def test_duplicate_rotation_cancels_luck_for_identical_bots():
    """Six copies of the same deterministic bot: each plays every seat's cards once per deal,
    so every bot's total must be exactly zero."""
    cfg = Config()
    entries = [Entry(f"call{i}", str(H / "call")) for i in range(6)]
    res = run_table(cfg, entries, deals=8, seed=11)
    assert [b["chips"] for b in res["bots"]] == [0] * 6
    assert all(b["hands"] == 48 for b in res["bots"])


def test_crashing_bot_is_restarted_then_benched(tmp_path):
    cfg = Config()
    entries = [Entry("crash", str(ROOT / "tests/bad_bots/crash"))] + [Entry(f"c{i}", str(H / "call")) for i in range(5)]
    res = run_table(cfg, entries, deals=10, seed=1, log_dir=tmp_path)
    b = res["bots"][0]
    assert b["stats"]["crashes"] == 3 and b["stats"]["restarts"] == 2 and b["benched"] == "crashed"
    assert sum(x["chips"] for x in res["bots"]) == 0


def test_exhibition_team_unranked(tmp_path):
    from league.store import Store
    from league.leaderboard import compute
    s = Store(tmp_path)
    a, _ = s.create_team("Alpha", "Cornell", "a@cornell.edu")
    b, _ = s.create_team("Bravo", "", "b@example.com")
    s.set_exhibition(b, True)
    assert s.exhibition_ids() == {b}
    assert compute(s)["rows"] == []  # no nights yet; just make sure it runs with the new column


def test_each_seat_rotation_gets_a_fresh_process(tmp_path):
    """A bot must never see the same deal twice in one process: every rotation pass starts
    fresh bots, so the memory bot never reports a repeated board, and it starts once per seat."""
    cfg = Config()
    entries = [Entry("mem", str(ROOT / "tests/bad_bots/memory"))] + [Entry(f"c{i}", str(H / "call")) for i in range(5)]
    res = run_table(cfg, entries, deals=12, seed=5, log_dir=tmp_path)
    err = res["bots"][0]["stderr_tail"]
    assert "REPEAT" not in err
    sessions = [l for l in err.splitlines() if l.startswith("session pid=")]
    assert len(sessions) == 6 and len({l.split()[1] for l in sessions}) == 6
    assert all("hands=12" in l for l in sessions)
    assert res["bots"][0]["hands"] == 72 and res["bots"][0]["stats"]["crashes"] == 0
    assert sum(b["chips"] for b in res["bots"]) == 0
    assert all(b["groups"] == 12 for b in res["bots"])


def test_nightly_seed_is_random_when_not_given():
    import inspect
    from league import nightly
    src = inspect.getsource(nightly.run_night)
    assert "secrets.randbits" in src and "int(time.time())" not in src


def test_validate_rejects_nan_and_infinity():
    legal = {"fold": True, "check": False, "call": True, "raise": {"min": 200, "max": 10000}}
    for amt in (float("nan"), float("inf"), float("-inf")):
        assert _validate({"action": "raise", "amount": amt}, legal, 100) == (None, 0)


def test_garbage_replies_only_hurt_that_bot(tmp_path):
    """NaN, Infinity, a 5,000-digit number and deep nesting used to crash the whole table.
    Now each is an invalid move by that bot and the match finishes for everyone."""
    cfg = Config()
    entries = [Entry("junk", str(ROOT / "tests/bad_bots/badjson"))] + [Entry(f"c{i}", str(H / "call")) for i in range(5)]
    res = run_table(cfg, entries, deals=6, seed=3, log_dir=tmp_path)
    junk = res["bots"][0]
    assert junk["stats"]["invalid"] > 0 and junk["stats"]["crashes"] == 0
    assert all(b["stats"]["invalid"] == 0 and b["stats"]["timeouts"] == 0 for b in res["bots"][1:])
    assert all(b["hands"] == 36 for b in res["bots"])
    assert sum(b["chips"] for b in res["bots"]) == 0


def test_time_bank_resets_every_pass(tmp_path):
    """Each seat-rotation pass has its own bank (told in the start message), so running out in
    one pass does not leave the bot folding for the rest of the match."""
    cfg = Config()
    entries = [Entry("slow", str(ROOT / "tests/bad_bots/slowpoke"))] + [Entry(f"c{i}", str(H / "call")) for i in range(5)]
    res = run_table(cfg, entries, deals=10, seed=4, log_dir=tmp_path)
    slow = res["bots"][0]
    err = slow["stderr_tail"]
    assert err.count("start bank_ms=5000") == 6
    assert err.count("time bank used up") == 6        # ran out once in every pass, never benched
    assert slow["benched"] == ""
    assert sum(b["chips"] for b in res["bots"]) == 0


def test_deal_seeds_are_long():
    from league.match import deal_seed
    assert deal_seed(1, 0).bit_length() > 200 and deal_seed(1, 0) != deal_seed(1, 1)
