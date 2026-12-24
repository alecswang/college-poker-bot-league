import random
from pokerbot import Bot, call, check, fold, run
class RandomBot(Bot):
    def act(self, s):
        r = random.random()
        if s.can_raise and r < 0.15:
            return s.clamp_raise(random.randint(s.min_raise, min(s.max_raise, s.min_raise + s.pot)))
        if r < 0.6:
            return call() if s.to_call else check()
        return check() if s.can_check else fold()
run(RandomBot())
