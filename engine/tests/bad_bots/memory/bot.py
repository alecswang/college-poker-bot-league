# Remembers every board it has seen and reports on stderr if a board ever comes back in the
# same process. With one fresh process per seat-rotation pass, that should never happen.
import os
import sys
from pokerbot import Bot, call, check, run
class Memory(Bot):
    seen = set()
    def on_start(self, info):
        print(f"session pid={os.getpid()} hands={info.get('hands')}", file=sys.stderr); sys.stderr.flush()
    def act(self, s):
        return call() if s.to_call else check()
    def on_hand_end(self, result):
        b = tuple(result.get("board") or [])
        if len(b) == 5:
            if b in self.seen:
                print("REPEAT board seen again in the same process", file=sys.stderr); sys.stderr.flush()
            self.seen.add(b)
run(Memory())
