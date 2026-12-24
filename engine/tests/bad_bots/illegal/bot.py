# Sends illegal actions: raises below the minimum, checks facing a bet, unknown verbs.
from pokerbot import Bot, run
class Illegal(Bot):
    n = 0
    def act(self, s):
        self.n += 1
        return [{"action": "raise", "amount": 1}, {"action": "check"}, {"action": "dance"},
                {"action": "raise", "amount": "lots"}][self.n % 4]
run(Illegal())
