"""Fill a Store with fake teams and finished nights (for page, card and results-email tests)."""
import json
import random

from league.store import Store


def fake_league(data_dir, teams=8, nights=2, seed=1, exhibition=(), optout=(), disabled=()):
    store = Store(data_dir)
    rng = random.Random(seed)
    ids = []
    for i in range(teams):
        tid, _ = store.register_team(f"Team {i}", f"School {i % 3}", f"p{i}@school{i % 3}.edu",
                                     [{"name": f"Pat{i} Lee", "email": f"p{i}@school{i % 3}.edu"}]
                                     + ([{"name": f"Sam{i} Kim", "email": f"s{i}@school{i % 3}.edu"}] if i % 2 else []))
        ids.append(tid)
    for t in exhibition:
        store.set_exhibition(ids[t])
    for t in optout:
        store.set_email_optout(ids[t])
    for t in disabled:
        store.withdraw(ids[t])
    for n in range(nights):
        nid = store.start_night("nightly", n + 1, {})
        for r in range(3):
            bots = []
            for i, tid in enumerate(ids):
                skill = (teams - i) * 40
                chips = int(rng.gauss(skill, 300)) * 6
                bots.append({"scored": True, "submission_id": i + 1, "team_id": tid, "hands": 600, "chips": chips,
                             "groups": 100, "group_sum": chips, "group_sumsq": chips * chips / 100 + 1e6, "vpip": 150,
                             "pfr": 90, "benched": "", "stats": {}})
            store.save_match(nid, r, 0, {"seed": 1, "bots": bots}, "")
        store.finish_night(nid, "done")
    return store, ids
