"""Public hand logs and past nights on the leaderboard: python -m pytest tests/test_publiclogs.py -q"""
import io
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from league.config import Config  # noqa: E402
from league.match import Entry, run_table  # noqa: E402
from league.publiclogs import export_night  # noqa: E402
from league.store import Store  # noqa: E402
from league.web import create_app  # noqa: E402

H = ROOT / "league" / "house_bots"


def test_night_zip_has_every_table_with_all_cards(tmp_path):
    cfg = Config(data_dir=str(tmp_path))
    store = Store(cfg.data)
    a, tok = store.create_team("Alpha", "Cornell", "a@cornell.edu")
    b, _ = store.create_team("Bravo", "Michigan", "b@umich.edu")
    nid = store.start_night("nightly", 1, {})
    entries = [Entry(f"team{a}", str(H / "call"), team_id=a), Entry(f"team{b}", str(H / "starter"), team_id=b),
               Entry(f"team{a}~copy0", str(H / "call"), scored=False, team_id=a)] + \
              [Entry(f"house:random#{i}", str(H / "random"), scored=False) for i in range(3)]
    d = cfg.data / "nights" / str(nid) / "r00_t00"
    store.save_match(nid, 0, 0, run_table(cfg, entries, deals=4, seed=9, log_dir=d), str(d))
    store.finish_night(nid)
    z = zipfile.ZipFile(export_night(store, cfg.data, nid))
    meta = json.loads(z.read("tables.json"))
    players = meta["tables"][0]["players"]
    assert players["p0"] == {"team": "Alpha", "scored": True} and players["p1"]["team"] == "Bravo"
    assert players["p2"] == {"team": "copy of Alpha", "scored": False}
    import gzip
    hands = [json.loads(l) for l in gzip.decompress(z.read("tables/r00_t00.jsonl.gz")).splitlines()]
    assert len(hands) == 24 and all(len(h["hole_cards"]) == 6 for h in hands)
    blob = b"".join(z.read(n) for n in z.namelist())
    assert tok.encode() not in blob and b"cornell.edu" not in blob   # no tokens or emails

    c = TestClient(create_app(cfg, run_worker=False))
    home = c.get("/").text
    assert f'href="/logs/night_{nid}.zip"' in home and f'href="/?night={nid}"' in home and "last night" in home
    assert "Alpha" in c.get(f"/?night={nid}").text
    r = c.get(f"/logs/night_{nid}.zip")
    assert r.status_code == 200 and zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert c.get("/logs/..%2Fleague.sqlite3").status_code == 404
    assert c.get("/logs/night_99.zip").status_code == 404
    assert c.get("/?night=99").status_code == 404


def test_mail_falls_back_to_second_sender(monkeypatch):
    from league import mailer
    cfg = Config()
    cfg.mail.host, cfg.mail.fallback_host = "smtp-relay.brevo.com", "smtp.resend.com"
    used = []

    def fake(m, host, *a):
        used.append(host)
        if host == "smtp-relay.brevo.com":
            raise OSError("daily limit")
    monkeypatch.setattr(mailer, "_send", fake)
    mailer.send(cfg, "a@x.edu", "s", "t", "<p>t</p>")
    assert used == ["smtp-relay.brevo.com", "smtp.resend.com"]
    cfg.mail.fallback_host = ""
    used.clear()
    import pytest
    with pytest.raises(OSError):
        mailer.send(cfg, "a@x.edu", "s", "t", "<p>t</p>")
