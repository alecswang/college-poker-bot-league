# Plays normally, then crashes with an exception on its 30th decision (and again after each restart).
import sys
from pokerbot import Bot, call, check, run
class Crash(Bot):
    n = 0
    def act(self, s):
        self.n += 1
        if self.n == 30:
            print("about to crash", file=sys.stderr); sys.stderr.flush()
            import os; os._exit(3)
        return call() if s.to_call else check()
run(Crash())
