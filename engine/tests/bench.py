"""Throughput benchmark: N copies of house/example bots, one nightly run. python tests/bench.py BOTS ROUNDS DEALS"""
import io, shutil, sys, tempfile, time, zipfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from league.config import Config
from league.nightly import run_night
from league.store import Store
from league.submissions import extract

n_bots, rounds, deals = (int(x) for x in sys.argv[1:4])
data = Path(tempfile.mkdtemp(prefix="bench-"))
cfg = Config(data_dir=str(data))
store = Store(cfg.data)
kinds = [ROOT / "sdk/starter_bot", ROOT / "league/house_bots/call", ROOT / "league/house_bots/random", ROOT / "examples/raise_bot"]
for i in range(n_bots):
    tid, _ = store.create_team(f"bench{i}")
    sid = store.add_submission(tid, "x")
    d = data / "submissions" / str(tid) / str(sid)
    shutil.copytree(kinds[i % len(kinds)], d / "bot")
    store.update_submission(sid, path=str(d))
    store.activate_submission(sid)
t = time.time()
run_night(store, cfg, rounds=rounds, deals=deals, seed=1)
dt = time.time() - t
tables = rounds * -(-n_bots // cfg.game.players)
print(f"{n_bots} bots, {tables} tables x {deals * cfg.game.players} hands on {cfg.nightly.workers} workers: {dt:.0f}s "
      f"({dt / tables * cfg.nightly.workers:.1f} worker-seconds per table)")
shutil.rmtree(data)
