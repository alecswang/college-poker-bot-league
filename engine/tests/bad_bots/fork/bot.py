# Tries to spawn 500 processes at start (docker pids-limit is 64). Only run in docker mode.
import os, sys, time
from pokerbot import Bot, call, check, run
class Fork(Bot):
    def on_start(self, info):
        if os.environ.get("ALLOW_FORK_TEST") != "1" and not os.path.exists("/.dockerenv"):
            print("FORK: skipped outside docker", file=sys.stderr); return
        n = 0
        try:
            for _ in range(500):
                if os.fork() == 0:
                    time.sleep(30); os._exit(0)
                n += 1
        except OSError as e:
            print(f"FORK: stopped after {n} ({e})", file=sys.stderr)
        else:
            print(f"FORK: created {n} processes", file=sys.stderr)
    def act(self, s):
        return call() if s.to_call else check()
run(Fork())
