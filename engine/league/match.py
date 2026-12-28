"""Run one table: n bots, many deals, duplicate seat rotation.

Duplicate rotation: every deal (hole cards for each seat + board) is played n times, and each
time every bot moves one seat to the left, so each bot plays every seat's cards from every
position against the same opponents. Card luck cancels out across the n replays, which makes
results converge several times faster than random deals.

The table runs as n passes, one per seat rotation. Each pass plays every deal once at that
rotation, and every bot starts each pass as a fresh process (a fresh read-only container in
docker mode), so no bot can remember a deal's board or showdown from an earlier replay.

Stacks reset to `starting_stack` every hand (like ACPC/Pluribus evaluation), so a match is a
long series of independent hands and the score is chips won per hand.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import random
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import PROTOCOL_VERSION
from .botproc import BotProcess
from .config import Config
from .game import _validate, make_deal, play_hand


@dataclass
class Entry:
    name: str          # unique within the table, e.g. "team-42" or "house:call"
    bot_dir: str
    scored: bool = True
    submission_id: int | None = None
    team_id: int | None = None


@dataclass
class BotResult:
    name: str
    submission_id: int | None
    scored: bool
    team_id: int | None = None
    hands: int = 0
    chips: int = 0
    groups: int = 0          # number of deals (each = n rotated hands)
    group_sum: float = 0.0   # sum over deals of chips won in that deal
    group_sumsq: float = 0.0
    vpip: int = 0
    pfr: int = 0
    stats: dict = field(default_factory=dict)
    benched: str = ""
    stderr_tail: str = ""


def deal_seed(seed: int, d: int) -> int:
    """256-bit seed per deal from the table seed, so deals cannot be guessed by searching seeds."""
    return int.from_bytes(hashlib.sha256(f"{seed}:{d}".encode()).digest(), "big")


def run_table(cfg: Config, entries: list[Entry], deals: int, seed: int,
              log_dir: Path | None = None, progress=None) -> dict:
    g = cfg.game
    n = g.players
    assert len(entries) == n, f"need exactly {n} bots, got {len(entries)}"
    hands_total = deals * n
    # Each seat-rotation pass is its own session of `deals` hands with its own time bank.
    bank = max(5.0, cfg.limits.time_bank_s_per_1000_hands * deals / 1000.0)
    ids = [f"p{j}" for j in range(n)]

    if log_dir:
        log_dir = Path(log_dir)
        log_dir.mkdir(parents=True, exist_ok=True)
        (log_dir / "players.json").write_text(json.dumps(
            [{"id": f"p{j}", "name": e.name, "team_id": e.team_id, "scored": e.scored} for j, e in enumerate(entries)]))
    bots = [BotProcess(cfg, Path(e.bot_dir), e.name, bank) for e in entries]
    results = [BotResult(e.name, e.submission_id, e.scored, e.team_id) for e in entries]

    def _start_msg(passes_hands):
        return lambda j: {"protocol": PROTOCOL_VERSION, "players": n, "small_blind": g.small_blind,
                          "big_blind": g.big_blind, "starting_stack": g.starting_stack,
                          "hands": passes_hands, "time_bank_ms": int(bank * 1000), "you": ids[j]}
    msg = _start_msg(deals)   # each pass is its own session of `deals` hands for the bot

    def _parallel(fn):
        threads = [threading.Thread(target=fn, args=(j,)) for j in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    full_log = gzip.open(log_dir / "hands.jsonl.gz", "wt") if log_dir else None
    views = ([gzip.open(log_dir / f"view_{j}.jsonl.gz", "wt") for j in range(n)] if log_dir else None)
    t_start = time.monotonic()
    hand_no = 0
    deal_chips = [[0] * n for _ in range(deals)]
    try:
        for r in range(n):
            if r == 0:
                _parallel(lambda j: bots[j].start(msg(j)))
            else:
                _parallel(lambda j: bots[j].restart_fresh(msg(j), bank))
            bot_at_seat = [0] * n
            for j in range(n):
                bot_at_seat[(j + r) % n] = j
            seat_ids = [ids[bot_at_seat[s]] for s in range(n)]
            for d in range(deals):
                deal = make_deal(random.Random(deal_seed(seed, d)), n)
                for s in range(n):
                    bots[bot_at_seat[s]].notify({
                        "type": "hand_start", "hand": hand_no, "seat": s,
                        "hole_cards": deal.hole[s], "players": seat_ids,
                        "button": n - 1 if n > 2 else 1,
                    })

                def ask(seat, req, _bas=bot_at_seat, _ids=seat_ids):
                    req["players"] = _ids
                    bot = bots[_bas[seat]]
                    reply = bot.act(req)
                    if reply is not None and _validate(reply, req["legal"], req["to_call"])[0] is None:
                        bot.note_invalid()
                    return reply

                res = play_hand(deal, g, ask, hand_no)
                for s in range(n):
                    j = bot_at_seat[s]
                    br = results[j]
                    br.hands += 1
                    br.chips += res.payoffs[s]
                    deal_chips[d][j] += res.payoffs[s]
                    pre = [h for h in res.history if h["seat"] == s and h["street"] == "preflop"]
                    if any(h["action"] in ("call", "raise") for h in pre):
                        br.vpip += 1
                    if any(h["action"] == "raise" for h in pre):
                        br.pfr += 1
                end = {"type": "hand_end", "hand": hand_no, "board": res.board,
                       "payoffs": res.payoffs, "shown": {str(k): v for k, v in res.shown.items()},
                       "history": res.history, "players": seat_ids}
                for s in range(n):
                    bots[bot_at_seat[s]].notify(end)
                if full_log:
                    full_log.write(json.dumps(dict(end, hole_cards=deal.hole, deal=d, rotation=r)) + "\n")
                    for s in range(n):
                        views[bot_at_seat[s]].write(json.dumps(dict(end, seat=s, hole_cards=deal.hole[s])) + "\n")
                hand_no += 1
                if progress:
                    progress(r * deals + d + 1, n * deals)
        for d in range(deals):
            for j in range(n):
                results[j].groups += 1
                results[j].group_sum += deal_chips[d][j]
                results[j].group_sumsq += deal_chips[d][j] ** 2
    finally:
        for b in bots:
            b.close()
        if full_log:
            full_log.close()
            for v in views:
                v.close()

    for j, b in enumerate(bots):
        results[j].stats = {k: (round(v, 2) if isinstance(v, float) else v) for k, v in b.stats.items()}
        results[j].stats["restarts"] = b.restarts
        results[j].benched = b.auto_reason
        results[j].stderr_tail = b.stderr_tail()
        if log_dir:
            (log_dir / f"stderr_{j}.txt").write_text(results[j].stderr_tail)
    return {
        "seed": seed, "deals": deals, "hands": hands_total, "players": n,
        "seconds": round(time.monotonic() - t_start, 2),
        "big_blind": g.big_blind,
        "bots": [r.__dict__ for r in results],
    }


def mbb_per_hand(chips: float, hands: int, big_blind: int) -> float:
    return 0.0 if hands == 0 else chips / hands / big_blind * 1000.0
