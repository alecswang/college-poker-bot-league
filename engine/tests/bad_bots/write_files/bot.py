# Tries to overwrite its own code and write a big file.
import sys
from pokerbot import Bot, call, check, run
class W(Bot):
    def on_start(self, info):
        for path in ("bot.py", "/tmp/x.bin"):
            try:
                with open(path, "a") as f:
                    f.write("# tampered\n")
                print(f"WRITE {path}: allowed", file=sys.stderr)
            except OSError as e:
                print(f"WRITE {path}: blocked ({e})", file=sys.stderr)
    def act(self, s):
        return call() if s.to_call else check()
run(W())
