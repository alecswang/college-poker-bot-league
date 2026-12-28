"""Nightly run: every active bot plays `rounds` tables against random opponents."""
from __future__ import annotations

import logging
import random
import secrets
import time
import traceback
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

from .config import Config
from .match import Entry, run_table
from .store import Store
from .submissions import house_entries

log = logging.getLogger("league.nightly")


def build_schedule(bots: list[Entry], n: int, rounds: int, rng: random.Random) -> list[list[list[Entry]]]:
    """rounds -> tables -> n entries. Every real bot sits at exactly one scored seat per round.
    Short tables are filled with unscored copies of other real bots (or house bots if there
    are fewer real bots than seats), so nobody gets an easy table full of house bots."""
    schedule = []
    for _ in range(rounds):
        order = bots[:]
        rng.shuffle(order)
        tables = [order[i:i + n] for i in range(0, len(order), n)]
        for t in tables:
            missing = n - len(t)
            if not missing:
                continue
            pool = [b for b in bots if b not in t]
            if len(pool) >= missing:
                for k, b in enumerate(rng.sample(pool, missing)):
                    t.append(Entry(f"{b.name}~copy{k}", b.bot_dir, scored=False,
                                   submission_id=b.submission_id, team_id=b.team_id))
            else:
                t.extend(pool_copy(pool, missing, rng))
        schedule.append(tables)
    return schedule


def pool_copy(pool: list[Entry], missing: int, rng: random.Random) -> list[Entry]:
    out = [Entry(f"{b.name}~copy{k}", b.bot_dir, scored=False, submission_id=b.submission_id, team_id=b.team_id)
           for k, b in enumerate(pool)]
    return out + house_entries(missing - len(out))


def _run(cfg: Config, entries: list[Entry], deals: int, seed: int, log_dir: str):
    try:
        return run_table(cfg, entries, deals, seed, Path(log_dir)), ""
    except Exception:
        return None, traceback.format_exc()


def run_night(store: Store, cfg: Config, label: str = "nightly", rounds: int | None = None,
              deals: int | None = None, team_ids: list[int] | None = None, seed: int | None = None,
              workers: int | None = None) -> int | None:
    nc = cfg.nightly
    rounds = rounds or nc.rounds
    deals = deals or nc.deals_per_table
    workers = workers or nc.workers
    seed = seed if seed is not None else secrets.randbits(63)   # unguessable; a time-based seed could be predicted
    from .sandbox import healthy
    ok, why = healthy(cfg)
    if not ok:
        raise RuntimeError(f"sandbox not ready, nightly run not started: {why}")
    subs = store.active_submissions()
    if team_ids:
        subs = [s for s in subs if s["team_id"] in team_ids]
    if not subs:
        log.warning("no active submissions; nothing to run")
        return None
    bots = [Entry(f"team{s['team_id']}", str(Path(s["path"]) / "bot"), scored=True,
                  submission_id=s["id"], team_id=s["team_id"]) for s in subs]
    rng = random.Random(seed)
    schedule = build_schedule(bots, cfg.game.players, rounds, rng)
    night_id = store.start_night(label, seed, {"rounds": rounds, "deals": deals, "bots": len(bots),
                                               "players": cfg.game.players})
    base = cfg.data / "nights" / str(night_id)
    jobs = []
    for r, tables in enumerate(schedule):
        for t, entries in enumerate(tables):
            tseed = rng.randrange(1 << 63)
            jobs.append((r, t, entries, tseed, str(base / f"r{r:02d}_t{t:02d}")))
    log.info("night %s: %d bots, %d tables, %d hands per table, %d workers",
             night_id, len(bots), len(jobs), deals * cfg.game.players, workers)
    t0 = time.time()
    failed = 0
    with ProcessPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(_run, cfg, e, deals, s, d): (r, t, d) for r, t, e, s, d in jobs}
        for i, f in enumerate(as_completed(futs), 1):
            r, t, d = futs[f]
            result, err = f.result()
            if err:
                failed += 1
                log.error("table r%d t%d failed:\n%s", r, t, err)
                store.save_match(night_id, r, t, {"seed": None}, d, error=err[-4000:])
            else:
                store.save_match(night_id, r, t, result, d)
            log.info("  %d/%d tables done (%.0fs)", i, len(jobs), time.time() - t0)
    store.finish_night(night_id, "done" if not failed else f"done with {failed} failed tables")
    return night_id
