"""Starter bot: preflop hand chart + postflop Monte Carlo equity vs pot odds.

Copy this folder, change act(), zip the folder (bot.py at the top level) and submit.
Allowed imports: the Python standard library, numpy and pokerkit.
"""
import random
import sys

from pokerbot import Bot, State, call, check, fold, run
from equity import equity

RANKS = "23456789TJQKA"


def preflop_score(cards):
    """Rough 0..1 strength of two hole cards."""
    r1, r2 = sorted((RANKS.index(c[0]) for c in cards), reverse=True)
    suited = cards[0][1] == cards[1][1]
    score = (r1 * 2 + r2) / 36.0
    if r1 == r2:
        score = 0.5 + r1 / 24.0
    if suited:
        score += 0.06
    if r1 - r2 == 1:
        score += 0.03
    return min(score, 1.0)


class StarterBot(Bot):
    def on_start(self, info):
        self.bb = info["big_blind"]
        self.n = info["players"]

    def act(self, s: State) -> dict:
        live = self.n - sum(s.folded)
        if s.street == "preflop":
            score = preflop_score(s.hole_cards)
            if score > 0.85:
                return s.clamp_raise(max(s.min_raise, 3 * self.bb + s.to_call * 2))
            if score > 0.6 and s.to_call <= 3 * self.bb:
                return call() if s.to_call else check()
            return check() if s.can_check else fold()

        eq = equity(s.hole_cards, s.board, opponents=max(1, live - 1), sims=200)
        pot_odds = s.to_call / (s.pot + s.to_call) if s.to_call else 0.0
        if eq > 0.75:
            return s.clamp_raise(s.my_bet + s.to_call + s.pot * 0.75)
        if eq > pot_odds + 0.05:
            return call() if s.to_call else check()
        return check() if s.can_check else fold()


if __name__ == "__main__":
    run(StarterBot())
