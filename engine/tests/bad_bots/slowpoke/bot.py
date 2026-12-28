# Thinks 0.6 s on every decision, so it uses up a 5 s time bank part way through each pass.
import sys, time
sys.path.insert(0, __file__.rsplit("/", 1)[0])
from pokerbot import Bot, run, check, call
class Slow(Bot):
    def on_start(self, info):
        print("start bank_ms=%s" % info.get("time_bank_ms"), file=sys.stderr, flush=True)
    def act(self, s):
        time.sleep(0.6)
        return check() if s.can_check else call()
run(Slow())
