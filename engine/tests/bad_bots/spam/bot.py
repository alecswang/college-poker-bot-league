# Answers every request with a 10 MB line.
import json, sys
for line in sys.stdin:
    m = json.loads(line)
    if m["type"] == "start":
        print(json.dumps({"ready": True, "id": m["id"]}), flush=True)
    elif m["type"] == "act":
        sys.stdout.write("x" * 10_000_000 + "\n"); sys.stdout.flush()
