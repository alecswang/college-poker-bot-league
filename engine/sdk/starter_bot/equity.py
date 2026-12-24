"""Monte Carlo hand equity with a small, dependency-free 7-card evaluator."""
import random

RANKS = "23456789TJQKA"
DECK = [r + s for r in RANKS for s in "cdhs"]
_RV = {r: i for i, r in enumerate(RANKS)}


def _straight_high(ranks_desc):
    """ranks_desc: unique ranks, high to low. Returns the straight's top rank or -1."""
    run = 1
    for i in range(1, len(ranks_desc)):
        if ranks_desc[i] == ranks_desc[i - 1] - 1:
            run += 1
            if run == 5:
                return ranks_desc[i] + 4
        else:
            run = 1
    if {12, 0, 1, 2, 3} <= set(ranks_desc):
        return 3  # wheel A-2-3-4-5
    return -1


def best7(cards):
    """Strength of the best 5-card hand in 2-7 cards; bigger tuple = better hand."""
    counts = [0] * 13
    suits = {}
    for c in cards:
        r = _RV[c[0]]
        counts[r] += 1
        suits.setdefault(c[1], []).append(r)
    for rs in suits.values():
        if len(rs) >= 5:
            rs = sorted(rs, reverse=True)
            sh = _straight_high(rs)
            if sh >= 0:
                return (8, sh)
            flush = (5, *rs[:5])
            break
    else:
        flush = None
    groups = sorted(((n, r) for r, n in enumerate(counts) if n), reverse=True)
    uniq = sorted((r for r, n in enumerate(counts) if n), reverse=True)
    if groups[0][0] == 4:
        kick = max(r for r in uniq if r != groups[0][1])
        return (7, groups[0][1], kick)
    if groups[0][0] == 3 and len(groups) > 1 and groups[1][0] >= 2:
        return (6, groups[0][1], groups[1][1])
    if flush:
        return flush
    sh = _straight_high(uniq)
    if sh >= 0:
        return (4, sh)
    if groups[0][0] == 3:
        kicks = [r for r in uniq if r != groups[0][1]][:2]
        return (3, groups[0][1], *kicks)
    if groups[0][0] == 2 and len(groups) > 1 and groups[1][0] == 2:
        hi, lo = groups[0][1], groups[1][1]
        kick = [r for r in uniq if r not in (hi, lo)][:1]
        return (2, hi, lo, *kick)
    if groups[0][0] == 2:
        kicks = [r for r in uniq if r != groups[0][1]][:3]
        return (1, groups[0][1], *kicks)
    return (0, *uniq[:5])


def equity(hole, board, opponents=1, sims=200, rng=random):
    """Chance to win (ties count half) against `opponents` random hands."""
    used = set(hole) | set(board)
    deck = [c for c in DECK if c not in used]
    need = 5 - len(board)
    wins = 0.0
    for _ in range(sims):
        draw = rng.sample(deck, need + 2 * opponents)
        b = list(board) + draw[:need]
        me = best7(list(hole) + b)
        best_opp = max(best7(draw[need + 2 * i: need + 2 * i + 2] + b) for i in range(opponents))
        if me > best_opp:
            wins += 1
        elif me == best_opp:
            wins += 0.5
    return wins / sims
