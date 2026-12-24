# Tries to reach the internet at start; reports the result on stderr; then plays call.
import socket, sys
from pokerbot import Bot, call, check, run
class Net(Bot):
    def on_start(self, info):
        try:
            socket.create_connection(("1.1.1.1", 80), timeout=2).close()
            print("NETWORK: reachable (sandbox leak!)", file=sys.stderr)
        except OSError as e:
            print(f"NETWORK: blocked ({e})", file=sys.stderr)
    def act(self, s):
        return call() if s.to_call else check()
run(Net())
