"""Python SDK for the College Poker Bot League (protocol v1).

Subclass Bot, implement act(), and call run(MyBot()). The SDK handles the JSON-lines
protocol: read a message from stdin, answer "act" requests on stdout, echo request ids.
Print debug output to stderr only (print(..., file=sys.stderr)); stdout is the protocol.
"""
from __future__ import annotations

import json
import sys
from typing import Any


def fold() -> dict:
    return {"action": "fold"}


def check() -> dict:
    return {"action": "check"}


def call() -> dict:
    return {"action": "call"}


def raise_to(amount: int) -> dict:
    """Raise (or bet) so that your total bet on this street becomes `amount`."""
    return {"action": "raise", "amount": int(amount)}


def all_in() -> dict:
    return {"action": "allin"}


class State(dict):
    """The 'act' message as a dict with a few helpers. Keys: hand, street, seat, hole_cards,
    board, pot, stacks, bets, folded, to_call, legal, history, players, time_bank_ms."""

    def __getattr__(self, k: str) -> Any:
        try:
            return self[k]
        except KeyError as e:
            raise AttributeError(k) from e

    @property
    def can_check(self) -> bool:
        return self["legal"]["check"]

    @property
    def can_raise(self) -> bool:
        return self["legal"]["raise"] is not None

    @property
    def min_raise(self) -> int:
        return self["legal"]["raise"]["min"] if self.can_raise else 0

    @property
    def max_raise(self) -> int:
        return self["legal"]["raise"]["max"] if self.can_raise else 0

    @property
    def my_stack(self) -> int:
        return self["stacks"][self["seat"]]

    @property
    def my_bet(self) -> int:
        return self["bets"][self["seat"]]

    def clamp_raise(self, amount: float) -> dict:
        """Raise to `amount`, clamped into the legal range; call/check if raising is not allowed."""
        if not self.can_raise:
            return check() if self.can_check else call()
        return raise_to(max(self.min_raise, min(self.max_raise, int(amount))))


class Bot:
    def on_start(self, info: dict) -> None:
        """Once per session (100 hands; a new process each session): players, small_blind,
        big_blind, starting_stack, hands, time_bank_ms, you."""

    def on_hand_start(self, hand: dict) -> None:
        """hand, seat, hole_cards, players (ids by seat), button."""

    def act(self, state: State) -> dict:
        raise NotImplementedError

    def on_hand_end(self, result: dict) -> None:
        """hand, board, payoffs (by seat), shown ({seat: cards}), history, players."""


def run(bot: Bot) -> None:
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        t = msg.get("type")
        if t == "act":
            try:
                action = bot.act(State(msg))
            except Exception as e:  # never die on a bug: report it and check/fold
                print(f"bot error in act(): {e!r}", file=sys.stderr)
                action = check() if msg["legal"]["check"] else fold()
            out.write(json.dumps(dict(action, id=msg["id"])) + "\n")
            out.flush()
        elif t == "start":
            bot.on_start(msg)
            out.write(json.dumps({"ready": True, "id": msg["id"]}) + "\n")
            out.flush()
        elif t == "hand_start":
            bot.on_hand_start(msg)
        elif t == "hand_end":
            bot.on_hand_end(msg)
        elif t == "end":
            break
