# Speaks the protocol by hand and writes junk to stdout on every request.
import json, sys
for line in sys.stdin:
    m = json.loads(line)
    if m["type"] == "start":
        print(json.dumps({"ready": True, "id": m["id"]}), flush=True)
    elif m["type"] == "act":
        print("I think I will call here!!!", flush=True)
