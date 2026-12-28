"""One hand of No-Limit Hold'em, driven by PokerKit (MIT license).

The engine deals fixed cards (so a deal can be replayed with seats rotated) and asks a
callback for each decision. Seat numbers are PokerKit's player indices:
seat 0 = small blind, seat 1 = big blind, ..., seat n-1 = button.
Heads-up (2 players) follows PokerKit's heads-up convention.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Callable

from pokerkit import Automation, NoLimitTexasHoldem

from .config import GameConfig

RANKS = "23456789TJQKA"
SUITS = "cdhs"
DECK = [r + s for r in RANKS for s in SUITS]
STREETS = ["preflop", "flop", "turn", "river"]

_AUTOMATIONS = (
    Automation.ANTE_POSTING,
    Automation.BET_COLLECTION,
    Automation.BLIND_OR_STRADDLE_POSTING,
    Automation.HOLE_CARDS_SHOWING_OR_MUCKING,
    Automation.HAND_KILLING,
    Automation.CHIPS_PUSHING,
    Automation.CHIPS_PULLING,
    Automation.RUNOUT_COUNT_SELECTION,
)


@dataclass
class Deal:
    hole: list[list[str]]   # hole[seat] = [c1, c2]
    board: list[str]        # 5 cards


def make_deal(rng: random.Random, players: int) -> Deal:
    cards = DECK[:]
    rng.shuffle(cards)
    hole = [cards[2 * i: 2 * i + 2] for i in range(players)]
    board = cards[2 * players: 2 * players + 5]
    return Deal(hole, board)


@dataclass
class HandResult:
    payoffs: list[int]
    board: list[str]
    history: list[dict]
    shown: dict[int, list[str]]
    folded: list[bool]
    substituted: list[int] = field(default_factory=list)  # seats whose action was replaced


# A decision callback gets (seat, request_dict) and returns an action dict or None.
AskFn = Callable[[int, dict], "dict | None"]


def play_hand(deal: Deal, cfg: GameConfig, ask: AskFn, hand_no: int = 0,
              players_ids: list[str] | None = None) -> HandResult:
    n = cfg.players
    st = NoLimitTexasHoldem.create_state(
        _AUTOMATIONS, True, 0, (cfg.small_blind, cfg.big_blind), cfg.big_blind,
        cfg.starting_stack, n,
    )
    for seat in range(n):
        st.deal_hole("".join(deal.hole[seat]))

    starting = list(st.starting_stacks)
    history: list[dict] = []
    substituted: list[int] = []
    board_i = 0
    folded = [False] * n

    while st.status:
        if st.actor_index is not None:
            seat = st.actor_index
            street = STREETS[st.street_index] if st.street_index is not None else "preflop"
            to_call = st.checking_or_calling_amount or 0
            can_raise = st.can_complete_bet_or_raise_to()
            legal = {
                "fold": to_call > 0,
                "check": to_call == 0,
                "call": to_call > 0,
                "raise": ({"min": st.min_completion_betting_or_raising_to_amount,
                           "max": st.max_completion_betting_or_raising_to_amount}
                          if can_raise else None),
            }
            req = {
                "hand": hand_no,
                "street": street,
                "seat": seat,
                "hole_cards": list(deal.hole[seat]),
                "board": list(deal.board[:board_i]),
                "pot": sum(starting) - sum(st.stacks),
                "stacks": list(st.stacks),
                "bets": list(st.bets),
                "folded": list(folded),
                "to_call": to_call,
                "legal": legal,
                "history": list(history),
            }
            act = ask(seat, req)
            try:
                kind, amount = _validate(act, legal, to_call)
            except Exception:       # anything odd in a reply is that bot's invalid move
                kind, amount = None, 0
            auto = kind is None
            if auto:  # invalid / missing -> check if possible, else fold
                substituted.append(seat)
                kind = "check" if legal["check"] else "fold"
            rec = {"seat": seat, "street": street, "action": kind}
            if kind == "fold":
                st.fold()
                folded[seat] = True
            elif kind in ("check", "call"):
                if kind == "call":
                    rec["amount"] = to_call
                st.check_or_call()
            else:
                st.complete_bet_or_raise_to(amount)
                rec["amount"] = amount
            if auto:
                rec["auto"] = True
            history.append(rec)
        elif st.can_burn_card():
            st.burn_card("??")
        elif st.can_deal_board():
            k = st.board_dealing_count
            st.deal_board("".join(deal.board[board_i: board_i + k]))
            board_i += k
        elif st.can_deal_hole():  # should not happen after initial deal
            raise RuntimeError("unexpected hole dealing")
        else:
            raise RuntimeError(f"engine stuck in state: {st.operations[-1]!r}")

    # Showdown: every player still in the hand shows (no mucking in this league).
    live = [s for s in range(n) if not folded[s]]
    shown = {s: list(deal.hole[s]) for s in live} if len(live) > 1 else {}
    return HandResult(
        payoffs=list(st.payoffs),
        board=list(deal.board[:board_i]),
        history=history,
        shown=shown,
        folded=folded,
        substituted=substituted,
    )


def _validate(act, legal, to_call):
    if not isinstance(act, dict):
        return None, 0
    kind = act.get("action")
    if not isinstance(kind, str):
        return None, 0
    kind = kind.lower()
    if kind == "fold":
        return ("fold", 0) if legal["fold"] else ("check", 0)  # folding with no bet = check
    if kind == "check":
        return ("check", 0) if legal["check"] else (None, 0)
    if kind == "call":
        if legal["call"]:
            return "call", to_call
        return ("check", 0) if legal["check"] else (None, 0)  # call of 0 = check
    if kind in ("raise", "bet"):
        r = legal["raise"]
        amt = act.get("amount")
        if r is None or isinstance(amt, bool) or not isinstance(amt, (int, float)):
            return None, 0
        try:
            amt = int(amt)          # NaN / Infinity raise here
        except (ValueError, OverflowError):
            return None, 0
        if amt < r["min"] or amt > r["max"]:
            return None, 0
        return "raise", amt
    if kind == "allin":
        r = legal["raise"]
        if r is not None:
            return "raise", r["max"]
        return ("call", to_call) if legal["call"] else ("check", 0)
    return None, 0
