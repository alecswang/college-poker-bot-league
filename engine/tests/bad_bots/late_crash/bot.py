# Passes the smoke test, then crashes after 1500 decisions (tests restarts during nightly play).
import os
from pokerbot import Bot, call, check, run
class Late(Bot):
    n = 0
    def act(self, s):
        self.n += 1
        if self.n == 1500:
            os._exit(1)
        return call() if s.to_call else check()
run(Late())
