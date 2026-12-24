# Thinks for 2 seconds on every 5th decision (limit is 1 s).
import time
from pokerbot import Bot, call, check, run
class Slow(Bot):
    n = 0
    def act(self, s):
        self.n += 1
        if self.n % 5 == 0:
            time.sleep(2)
        return call() if s.to_call else check()
run(Slow())
