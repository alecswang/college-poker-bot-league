# Raw protocol bot that answers with replies json.loads can choke on: NaN, Infinity,
# a 5,000-digit number and very deep nesting. Each must count as this bot's invalid move.
import sys
n = 0
for line in sys.stdin:
    if '"type":"start"' in line or '"type": "start"' in line:
        rid = line.split('"id":')[1].split(",")[0].split("}")[0]
        print('{"ready":true,"id":%s}' % rid.strip(), flush=True)
    elif '"type":"act"' in line:
        rid = line.split('"id":')[1].split(",")[0].split("}")[0].strip()
        n += 1
        k = n % 5
        if k == 0:
            out = '{"action":"raise","amount":NaN,"id":%s}' % rid
        elif k == 1:
            out = '{"action":"raise","amount":Infinity,"id":%s}' % rid
        elif k == 2:
            out = '{"action":"raise","amount":%s,"id":%s}' % ("9" * 5000, rid)
        elif k == 3:
            out = '{"action":"raise","amount":' + "[" * 20000 + "]" * 20000 + ',"id":%s}' % rid
        else:
            out = '{"action":"call","id":%s}' % rid
        print(out, flush=True)
    elif '"type":"end"' in line:
        break
