"""Local test table for the College Poker Bot League. No installs needed (Python 3.9+).

    python localplay.py mybot                    # your bot + 5 house bots, 100 deals x 6 seats
    python localplay.py mybot mybot2 --deals 300 # two of your bots + 4 house bots
    python localplay.py mybot --log hands.jsonl  # also write every hand to a file

Each folder you pass must have a bot.py. Your bot runs as its own process and talks the same
JSON-lines protocol as the real league, so if it works here it should work there.

Same format as the league: 6-max No-Limit Hold'em, blinds 50/100, 10,000-chip stacks that
reset every hand, and every deal is replayed 6 times with the seats rotated. Your bot gets
1 second per decision; a timeout, crash or illegal move becomes a check (or a fold if it
can't check). Score is milli-big-blinds won per hand (mbb/hand).

This is a quick practice table, not the official engine: the nightly matches run on the
league's engine (built on PokerKit), which also enforces the time bank and the sandbox.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import random
import subprocess
import sys
import threading
import time
from pathlib import Path

N, SB, BB, STACK = 6, 50, 100, 10_000
TIMEOUT = 1.0
RANKS = "23456789TJQKA"
DECK = [r + s for r in RANKS for s in "cdhs"]
STREETS = ["preflop", "flop", "turn", "river"]


# ---------- hand evaluation ----------

def _straight_high(ranks_desc):
    run = 1
    for i in range(1, len(ranks_desc)):
        if ranks_desc[i] == ranks_desc[i - 1] - 1:
            run += 1
            if run == 5:
                return ranks_desc[i] + 4
        else:
            run = 1
    if {12, 0, 1, 2, 3} <= set(ranks_desc):
        return 3
    return -1


def best7(cards):
    """Strength of the best 5-card hand; a bigger tuple is a better hand."""
    counts = [0] * 13
    suits = {}
    for c in cards:
        r = RANKS.index(c[0])
        counts[r] += 1
        suits.setdefault(c[1], []).append(r)
    flush = None
    for rs in suits.values():
        if len(rs) >= 5:
            rs = sorted(rs, reverse=True)
            sh = _straight_high(rs)
            if sh >= 0:
                return (8, sh)
            flush = (5, *rs[:5])
    groups = sorted(((n, r) for r, n in enumerate(counts) if n), reverse=True)
    uniq = sorted((r for r, n in enumerate(counts) if n), reverse=True)
    if groups[0][0] == 4:
        return (7, groups[0][1], max(r for r in uniq if r != groups[0][1]))
    if groups[0][0] == 3 and len(groups) > 1 and groups[1][0] >= 2:
        return (6, groups[0][1], groups[1][1])
    if flush:
        return flush
    sh = _straight_high(uniq)
    if sh >= 0:
        return (4, sh)
    if groups[0][0] == 3:
        return (3, groups[0][1], *[r for r in uniq if r != groups[0][1]][:2])
    if groups[0][0] == 2 and len(groups) > 1 and groups[1][0] == 2:
        hi, lo = groups[0][1], groups[1][1]
        return (2, hi, lo, *[r for r in uniq if r not in (hi, lo)][:1])
    if groups[0][0] == 2:
        return (1, groups[0][1], *[r for r in uniq if r != groups[0][1]][:3])
    return (0, *uniq[:5])


# ---------- players ----------

class HouseBot:
    """Simple opponents that run inside this script."""

    def __init__(self, name, style, rng):
        self.name, self.style, self.rng = name, style, rng
        self.stats = {"timeouts": 0, "invalid": 0, "crashes": 0}

    def notify(self, msg):
        pass

    def act(self, req):
        legal = req["legal"]
        if self.style == "call":
            return {"action": "call"} if legal["call"] else {"action": "check"}
        if self.style == "random":
            x = self.rng.random()
            if legal["raise"] and x < 0.15:
                lo, hi = legal["raise"]["min"], legal["raise"]["max"]
                return {"action": "raise", "amount": min(hi, lo + int(self.rng.random() * 2 * req["pot"]))}
            if legal["call"] and x < 0.75:
                return {"action": "call"}
            return {"action": "check"} if legal["check"] else {"action": "fold"}
        # "tight": raise good pairs and high cards, call medium, fold the rest
        a, b = sorted((RANKS.index(c[0]) for c in req["hole_cards"]), reverse=True)
        strong = a == b and a >= 8 or a >= 11 and b >= 10
        ok = a == b or a >= 10 and b >= 7
        if req["street"] != "preflop":
            made = best7(req["hole_cards"] + req["board"])[0]
            strong, ok = made >= 2, made >= 1
        if strong and legal["raise"]:
            return {"action": "raise", "amount": max(legal["raise"]["min"], min(legal["raise"]["max"], req["pot"]))}
        if ok and legal["call"] and req["to_call"] <= 4 * BB:
            return {"action": "call"}
        return {"action": "check"} if legal["check"] else {"action": "fold"}

    def close(self):
        pass

    def stderr_tail(self):
        return ""


class BotProcess:
    """Your bot, run as a separate process speaking JSON lines over stdin/stdout."""

    def __init__(self, name, folder):
        self.name, self.folder = name, Path(folder).resolve()
        self.stats = {"timeouts": 0, "invalid": 0, "crashes": 0}
        self.err = []
        self.dead = False
        self._start()

    def _start(self):
        self.p = subprocess.Popen(
            [sys.executable, "-u", "bot.py"], cwd=self.folder, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
        self.q = queue.Queue()
        threading.Thread(target=self._pump, args=(self.p.stdout, self.q), daemon=True).start()
        threading.Thread(target=self._pump_err, args=(self.p.stderr,), daemon=True).start()

    @staticmethod
    def _pump(stream, q):
        for line in stream:
            q.put(line)
        q.put(None)

    def _pump_err(self, stream):
        for line in stream:
            self.err.append(line)
            del self.err[:-200]

    def _send(self, msg):
        try:
            self.p.stdin.write(json.dumps(msg) + "\n")
            self.p.stdin.flush()
            return True
        except (BrokenPipeError, OSError, ValueError):
            return False

    def _read(self, timeout):
        try:
            line = self.q.get(timeout=timeout)
        except queue.Empty:
            return "timeout"
        return None if line is None else line

    def _crashed(self):
        self.stats["crashes"] += 1
        if self.stats["crashes"] > 2:
            self.dead = True
            return
        self._start()
        self.handshake(self.start_msg)

    def handshake(self, msg):
        self.start_msg = msg
        if not self._send(dict(msg, type="start", id=0)):
            return self._crashed()
        line = self._read(10)
        if line in (None, "timeout"):
            print(f"{self.name}: no ready reply within 10 s", file=sys.stderr)

    def notify(self, msg):
        if not self.dead and not self._send(msg):
            self._crashed()

    def act(self, req):
        if self.dead:
            return None
        self._id = getattr(self, "_id", 0) + 1
        if not self._send(dict(req, type="act", id=self._id, time_bank_ms=60000)):
            self._crashed()
            return None
        t_end = time.monotonic() + TIMEOUT
        while True:
            line = self._read(max(0.0, t_end - time.monotonic()))
            if line == "timeout":
                self.stats["timeouts"] += 1
                return None
            if line is None:
                self._crashed()
                return None
            try:
                reply = json.loads(line)
            except ValueError:
                self.stats["invalid"] += 1
                continue
            if isinstance(reply, dict) and reply.get("id") == self._id:
                return reply

    def close(self):
        if not self.dead:
            self._send({"type": "end"})
        try:
            self.p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.p.kill()

    def stderr_tail(self):
        return "".join(self.err)[-1500:]


# ---------- one hand ----------

def play_hand(hole, board, ask, hand_no, ids):
    """Seats: 0 = small blind, 1 = big blind, ..., N-1 = button. Returns (payoffs, history, shown, board_seen)."""
    stacks = [STACK] * N
    put = [0] * N            # chips put in this hand
    bets = [0] * N           # chips put in this street
    folded = [False] * N
    history = []

    def pay(s, amt):
        amt = min(amt, stacks[s])
        stacks[s] -= amt
        bets[s] += amt
        put[s] += amt

    pay(0, SB)
    pay(1, BB)
    seen = 0
    for st, street in enumerate(STREETS):
        if st > 0:
            seen = 3 if st == 1 else seen + 1
            bets = [0] * N
        live = [s for s in range(N) if not folded[s]]
        if len(live) == 1:
            break
        current = max(bets)
        min_inc = BB
        order = list(range(2, N)) + [0, 1] if st == 0 else list(range(N))
        to_act = [s for s in order if not folded[s] and stacks[s] > 0]
        while to_act and sum(1 for s in range(N) if not folded[s]) > 1:
            if sum(1 for s in range(N) if not folded[s] and stacks[s] > 0) <= 1 and \
                    all(bets[s] >= current or stacks[s] == 0 for s in range(N) if not folded[s]):
                break
            s = to_act.pop(0)
            to_call = min(current - bets[s], stacks[s])
            can_raise = stacks[s] > to_call
            r_min = min(current + min_inc, bets[s] + stacks[s])
            legal = {"fold": to_call > 0, "check": to_call == 0, "call": to_call > 0,
                     "raise": {"min": r_min, "max": bets[s] + stacks[s]} if can_raise else None}
            req = {"hand": hand_no, "street": street, "seat": s, "hole_cards": hole[s],
                   "board": board[:seen], "pot": sum(put), "stacks": list(stacks), "bets": list(bets),
                   "folded": list(folded), "to_call": to_call, "legal": legal,
                   "history": list(history), "players": ids}
            kind, amount = validate(ask(s, req), legal, to_call)
            rec = {"seat": s, "street": street, "action": kind}
            if kind is None:
                kind = "check" if legal["check"] else "fold"
                rec = {"seat": s, "street": street, "action": kind, "auto": True}
            if kind == "fold":
                folded[s] = True
            elif kind == "call":
                pay(s, to_call)
                rec["amount"] = to_call
            elif kind == "raise":
                inc = amount - current
                pay(s, amount - bets[s])
                if inc >= min_inc:
                    min_inc = inc
                current = max(current, amount)
                rec["amount"] = amount
                # everyone else still in with chips acts again
                to_act = [x for x in order[order.index(s) + 1:] + order[:order.index(s)]
                          if not folded[x] and stacks[x] > 0]
            history.append(rec)
    live = [s for s in range(N) if not folded[s]]
    if len(live) > 1:
        seen = 5
    payoffs = [-p for p in put]
    shown = {}
    if len(live) == 1:
        payoffs[live[0]] += sum(put)
    else:
        shown = {s: hole[s] for s in live}
        strength = {s: best7(hole[s] + board) for s in live}
        levels = sorted(set(put[s] for s in range(N) if put[s] > 0))
        prev = 0
        for lv in levels:
            pot = sum(min(put[s], lv) - min(put[s], prev) for s in range(N))
            elig = [s for s in live if put[s] >= lv]
            if elig:
                top = max(strength[s] for s in elig)
                win = [s for s in elig if strength[s] == top]
                share, rem = divmod(pot, len(win))
                for i, s in enumerate(win):
                    payoffs[s] += share + (1 if i < rem else 0)
            prev = lv
    return payoffs, history, shown, board[:seen]


def validate(act, legal, to_call):
    if not isinstance(act, dict) or not isinstance(act.get("action"), str):
        return None, 0
    kind = act["action"].lower()
    if kind == "fold":
        return ("fold", 0) if legal["fold"] else ("check", 0)
    if kind == "check":
        return ("check", 0) if legal["check"] else (None, 0)
    if kind == "call":
        return ("call", to_call) if legal["call"] else (("check", 0) if legal["check"] else (None, 0))
    if kind in ("raise", "bet"):
        r, amt = legal["raise"], act.get("amount")
        if r is None or isinstance(amt, bool) or not isinstance(amt, (int, float)):
            return None, 0
        amt = int(amt)
        return ("raise", amt) if r["min"] <= amt <= r["max"] else (None, 0)
    if kind == "allin":
        if legal["raise"]:
            return "raise", legal["raise"]["max"]
        return ("call", to_call) if legal["call"] else ("check", 0)
    return None, 0


# ---------- table ----------

def main():
    ap = argparse.ArgumentParser(description="Local practice table for the College Poker Bot League.")
    ap.add_argument("bots", nargs="+", help="folders that contain a bot.py (up to 6)")
    ap.add_argument("--deals", type=int, default=100, help="deals to play; each is played 6 times (default 100)")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--log", help="write every hand to this .jsonl file")
    a = ap.parse_args()
    if len(a.bots) > N:
        sys.exit(f"at most {N} bots")
    for b in a.bots:
        if not (Path(b) / "bot.py").exists():
            sys.exit(f"{b}: no bot.py in that folder")
    seed = a.seed if a.seed is not None else random.randrange(1 << 30)
    rng = random.Random(seed)
    players = [BotProcess(f"{Path(b).resolve().name}#{i}", b) for i, b in enumerate(a.bots)]
    styles = ["tight", "call", "random", "tight", "call"]
    k = len(players)
    players += [HouseBot(f"house:{styles[i]}#{k + i}", styles[i], random.Random(seed + i))
                for i in range(N - k)]
    ids = [f"p{j}" for j in range(N)]
    start = {"protocol": 1, "players": N, "small_blind": SB, "big_blind": BB,
             "starting_stack": STACK, "hands": a.deals * N}
    for j, p in enumerate(players):
        if isinstance(p, BotProcess):
            p.handshake(dict(start, you=ids[j]))
    chips = [0] * N
    hands = [0] * N
    log = open(a.log, "w") if a.log else None
    print(f"{N}-max NLHE, blinds {SB}/{BB}, stacks {STACK}, {a.deals} deals x {N} seats = {a.deals * N} hands, seed {seed}")
    t0 = time.time()
    hand_no = 0
    try:
        for d in range(a.deals):
            cards = DECK[:]
            rng.shuffle(cards)
            hole = [cards[2 * i:2 * i + 2] for i in range(N)]
            board = cards[2 * N:2 * N + 5]
            for r in range(N):
                at = [(s - r) % N for s in range(N)]          # at[seat] = player index
                seat_ids = [ids[at[s]] for s in range(N)]
                for s in range(N):
                    players[at[s]].notify({"type": "hand_start", "hand": hand_no, "seat": s,
                                           "hole_cards": hole[s], "players": seat_ids, "button": N - 1})

                def ask(seat, req, _at=at, _ids=seat_ids):
                    req["players"] = _ids
                    p = players[_at[seat]]
                    reply = p.act(req)
                    if reply is not None and validate(reply, req["legal"], req["to_call"])[0] is None:
                        p.stats["invalid"] += 1
                    return reply

                payoffs, history, shown, seen = play_hand(hole, board, ask, hand_no, seat_ids)
                assert sum(payoffs) == 0
                end = {"type": "hand_end", "hand": hand_no, "board": seen, "payoffs": payoffs,
                       "shown": {str(k): v for k, v in shown.items()}, "history": history, "players": seat_ids}
                for s in range(N):
                    players[at[s]].notify(end)
                    chips[at[s]] += payoffs[s]
                    hands[at[s]] += 1
                if log:
                    log.write(json.dumps(dict(end, hole_cards=hole)) + "\n")
                hand_no += 1
            if (d + 1) % max(1, a.deals // 10) == 0:
                print(f"  {d + 1}/{a.deals} deals ({time.time() - t0:.0f}s)", file=sys.stderr)
    finally:
        for p in players:
            p.close()
        if log:
            log.close()
    print(f"\n{'bot':24} {'mbb/hand':>10} {'timeouts':>9} {'invalid':>8} {'crashes':>8}")
    for j in sorted(range(N), key=lambda j: -chips[j]):
        p, st = players[j], players[j].stats
        mbb = chips[j] / hands[j] / BB * 1000 if hands[j] else 0
        print(f"{p.name:24} {mbb:>+10.1f} {st['timeouts']:>9} {st['invalid']:>8} {st['crashes']:>8}")
    for p in players:
        if p.stderr_tail().strip():
            print(f"\n--- stderr of {p.name} (last 1500 chars) ---\n{p.stderr_tail()}")


if __name__ == "__main__":
    main()
