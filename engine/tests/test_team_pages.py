"""Team pages, leaderboard search, result cards and the daily results email."""
import sys
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))
from fake_league import fake_league  # noqa: E402

from league import results_email  # noqa: E402
from league.config import Config  # noqa: E402
from league.web import create_app  # noqa: E402


def _app(tmp_path, **kw):
    store, ids = fake_league(tmp_path, **kw)
    cfg = Config()
    cfg.data_dir = str(tmp_path)
    return store, ids, cfg, TestClient(create_app(cfg, run_worker=False))


def test_leaderboard_has_search_and_team_links(tmp_path):
    store, ids, cfg, c = _app(tmp_path)
    r = c.get("/")
    assert r.status_code == 200 and 'id="find"' in r.text
    assert 'href="/team/team-0"' in r.text and 'data-q="team 0 school 0"' in r.text
    assert f'href="/team/{ids[0]}-' not in r.text            # links don't show the signup number


def test_team_page_card_and_preview_tags(tmp_path):
    store, ids, cfg, c = _app(tmp_path, exhibition=(2,))
    r = c.get("/team/team-0")
    assert r.status_code == 200
    assert "Night 2" in r.text and "Bot versions" not in r.text and "Every night" not in r.text
    assert r.text.index('img class="card"') < r.text.index('class="facts"')   # the card comes first
    assert 'og:image" content="https://league.pokerbotleague.com/team/team-0/card.jpg?night=2&amp;v=3"' in r.text
    assert 'twitter:card" content="summary_large_image"' in r.text and 'twitter:image" content=' in r.text
    assert "linkedin.com/sharing/share-offsite" in r.text and "x.com/intent/tweet" in r.text
    old = c.get(f"/team/{ids[0]}-team-0?night=1", follow_redirects=False)   # links already sent keep working
    assert old.status_code == 301 and old.headers["location"] == "/team/team-0?night=1"
    assert c.get(f"/team/{ids[0]}", follow_redirects=False).headers["location"] == "/team/team-0"
    jpg = c.get("/team/team-0/card.jpg?night=1")
    assert jpg.status_code == 200 and jpg.content[:3] == b"\xff\xd8\xff" and len(jpg.content) < 150_000
    webp = c.get("/team/team-0/card.webp?night=1")
    assert webp.status_code == 200 and webp.content[8:12] == b"WEBP" and 'type="image/webp"' in r.text
    png = c.get("/team/team-0/card.png?night=1")
    assert png.status_code == 200 and png.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert c.get("/team/team-2").status_code == 200          # exhibition team still has a page
    assert c.get("/team/999").status_code == 404 and c.get("/team/x").status_code == 404


def test_withdrawn_team_has_no_page_and_unplayed_team_says_so(tmp_path):
    store, ids, cfg, c = _app(tmp_path, disabled=(3,))
    assert c.get("/team/team-3").status_code == 404
    tid, _ = store.register_team("Fresh", "S", "f@s.edu", [{"name": "F", "email": "f@s.edu"}])
    r = c.get("/team/fresh")
    assert r.status_code == 200 and "No games yet" in r.text
    assert c.get("/team/fresh/card.png").status_code == 404


def test_names_that_slug_alike_get_distinct_links(tmp_path):
    from league.leaderboard import find_team, refresh_slugs, team_path
    store, ids, cfg, c = _app(tmp_path)
    a, _ = store.register_team("Ace High", "S", "a@s.edu", [{"name": "A", "email": "a@s.edu"}])
    b, _ = store.register_team("ace-high!", "S", "b@s.edu", [{"name": "B", "email": "b@s.edu"}])
    refresh_slugs(store)
    pa, pb = team_path(a, "Ace High"), team_path(b, "ace-high!")
    assert pa == "/team/ace-high" and pb.startswith("/team/ace-high-") and pa != pb
    assert find_team(store, pa[6:])[0]["id"] == a and find_team(store, pb[6:])[0]["id"] == b


def test_results_batch_skips_exhibition_optout_and_withdrawn(tmp_path):
    store, ids, cfg, c = _app(tmp_path, teams=8, exhibition=(1,), optout=(2,), disabled=(3,))
    b = results_email.build_batch(store, cfg)
    assert b["night"] == 2
    sent_to = {m["team_id"] for m in b["emails"]}
    assert ids[1] not in sent_to and ids[2] not in sent_to and ids[3] not in sent_to
    assert {s["why"] for s in b["skipped"]} == {"exhibition (unranked)", "stopped emails"}   # withdrawn: not on the board
    ranks = sorted(m["rank"] for m in b["emails"])
    of = b["emails"][0]["of"]
    assert of == 6 and len(ranks) == 5                     # 8 teams - withdrawn - exhibition = 6 ranked; one opted out
    m = next(m for m in b["emails"] if m["team_id"] == ids[5])
    assert m["subject"].startswith("Night 2 results: Team 5 is #") and m["cc"] == ["s5@school2.edu"]
    assert "Hi Pat5 and Sam5," in m["text"] and f"of {of} after Night 2" in m["html"]
    assert "unsubscribe?t=" in m["html"]


def test_results_auto_is_off_by_default_and_never_sends_twice(tmp_path, monkeypatch):
    store, ids, cfg, c = _app(tmp_path)
    sent = []
    monkeypatch.setattr(results_email, "send", lambda cfg, to, *a: sent.append(to))
    monkeypatch.setattr(results_email, "mail_enabled", lambda cfg: True)
    out = results_email.run(store, cfg, auto=True)
    assert "automatic sending is off" in out and not sent
    assert (cfg.data / "results_preview" / "night_2" / "sample.html").exists()
    cfg.results_email_auto = True
    out = results_email.run(store, cfg, auto=True, max_age_hours=1e9)
    assert "sent 8, failed 0" in out and len(sent) == 8
    out = results_email.run(store, cfg, auto=True, max_age_hours=1e9)
    assert "0 to send" in out and len(sent) == 8


def test_school_board_top3_average_with_empty_slots_as_zero(tmp_path):
    from league.leaderboard import compute, compute_schools, team_path
    store, ids, cfg, c = _app(tmp_path, teams=9, exhibition=(2,))
    board = compute(store)
    schools = compute_schools(store, board)
    by = {s["school"]: s for s in schools}
    assert by["School 2"]["teams"] == 2                    # team 2 is exhibition: left out
    s2 = by["School 2"]
    assert s2["score"] == round(sum(a["mbb_per_hand"] for a in s2["counted"]) / 3, 1)
    assert [s["rank"] for s in schools] == [1, 2, 3]
    r = c.get("/schools")
    assert r.status_code == 200 and "School vs school" in r.text and team_path(s2['best']['team_id'], s2['best']['team']) in r.text


def test_email_and_card_ranks_match_the_public_leaderboard(tmp_path):
    from league.leaderboard import compute, team_history
    store, ids, cfg, c = _app(tmp_path, teams=8, nights=3, seed=7)
    board = compute(store, window=cfg.nightly.board_window_nights)
    lb = {r["team_id"]: (r["rank"], r["mbb_per_hand"]) for r in board["rows"]}
    b = results_email.build_batch(store, cfg)
    for m in b["emails"]:
        assert (m["rank"], ) == (lb[m["team_id"]][0], )
        assert f"{lb[m['team_id']][1]:+.1f}" in m["text"]
    for tid in ids:
        h = team_history(store, tid, window=cfg.nightly.board_window_nights)[-1]
        assert (h["rank"], h["mbb"]) == lb[tid]


def test_public_board_is_last_night_alone_and_finals_window_stays(tmp_path):
    from league.leaderboard import compute, compute_night
    store, ids, cfg, c = _app(tmp_path, teams=6, nights=3, seed=3)
    assert cfg.nightly.board_window_nights == 1 and cfg.nightly.rank_window_nights == 3
    night = compute_night(store, 3)
    board = compute(store, window=cfg.nightly.board_window_nights)
    assert [r["team_id"] for r in board["rows"]] == [r["team_id"] for r in night["rows"]]


def test_no_finals_flag_keeps_rank_but_skips_the_cut(tmp_path):
    from league.leaderboard import compute
    store, ids, cfg, c = _app(tmp_path, teams=6)
    board = compute(store, window=cfg.nightly.rank_window_nights)
    top = [r["team_id"] for r in board["rows"] if r.get("rank")]
    store.set_no_finals(top[0])
    assert store.no_finals_ids() == {top[0]}
    again = compute(store, window=cfg.nightly.rank_window_nights)
    assert next(r for r in again["rows"] if r["team_id"] == top[0])["rank"] == 1   # still ranked on the board
    skip = store.no_finals_ids()
    cut = [r["team_id"] for r in again["rows"] if r.get("rank") and r["team_id"] not in skip][:3]
    assert top[0] not in cut and cut == top[1:4]


def test_school_tags_one_name_per_school(tmp_path):
    store, ids, cfg, c = _app(tmp_path, disabled=(3,))
    store.register_team("Bears", "Berkeley", "a@berkeley.edu", [{"name": "A", "email": "a@berkeley.edu"}])
    store.register_team("Bears 2", "UCB", "b@cs.berkeley.edu", [{"name": "B", "email": "b@cs.berkeley.edu"}])
    r = c.get("/api/school-tags")
    assert r.status_code == 200
    names = r.json()["schools"]
    assert names.count("UC Berkeley") == 1 and "UCB" not in names
    assert names == sorted(names, key=str.lower) and all(names)


def test_blank_school_shows_a_dash(tmp_path):
    store, ids, cfg, c = _app(tmp_path)
    with store.conn() as db:
        db.execute("update teams set school='' where id=?", (ids[1],))
    r = c.get("/")
    assert r.status_code == 200
    row = r.text.split('href="/team/team-1"')[1].split("</tr>")[0]
    assert "<td>&ndash;</td>" in row


def test_brevo_unsubscribe_hook_only_trusts_our_message_ids(tmp_path):
    store, ids, cfg, c = _app(tmp_path)
    t = store.team(ids[0])
    store.log_email(ids[0], t["contact"], "Night 2 results", "sent", "", "<abc.123@pokerbotleague.com>", "smtp-relay.brevo.com")
    # forged: right address, unknown message id -> ignored
    assert c.post("/hooks/brevo", json={"event": "unsubscribed", "email": t["contact"], "message-id": "<nope@x>"}).status_code == 200
    assert not store.team(ids[0])["email_optout"]
    # real event (Brevo may send it with or without angle brackets, as a list)
    r = c.post("/hooks/brevo", json=[{"event": "unsubscribed", "email": t["contact"].upper(), "message-id": "abc.123@pokerbotleague.com"}])
    assert r.status_code == 200 and store.team(ids[0])["email_optout"]
    assert c.post("/hooks/brevo", content=b"not json").status_code == 200
