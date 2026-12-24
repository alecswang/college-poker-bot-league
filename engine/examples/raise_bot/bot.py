"""Maniac: raises the pot whenever it can."""
from pokerbot import Bot, call, check, run
class RaiseBot(Bot):
    def act(self, s):
        if s.can_raise:
            return s.clamp_raise(s.my_bet + s.to_call + s.pot)
        return call() if s.to_call else check()
run(RaiseBot())
