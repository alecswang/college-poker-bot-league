# Tries to allocate 4 GB on its 10th decision (limit 1 GB).
import sys
from pokerbot import Bot, call, check, run
class Hog(Bot):
    n = 0
    def act(self, s):
        self.n += 1
        if self.n == 10:
            self.big = bytearray(4 * 1024 ** 3)
        return call() if s.to_call else check()
run(Hog())
