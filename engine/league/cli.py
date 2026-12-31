"""Command line: python -m league <command>.

  play BOT_DIR [BOT_DIR ...]   local simulator (fills empty seats with house bots)
  register NAME                create a team, print its token
  import-signups CSV           create teams from the signup form's CSV export, write their tokens
  token TEAM_ID [--email]      issue a new token for a team (the old one stops working); --email sends it without showing it
  test-email ADDRESS           send a sample token email to check mail settings
  submit TEAM_TOKEN ZIP        submit a bot zip
  worker [--once]              smoke-test pending submissions
  nightly                      run tonight's matches for all active bots
  finals --top 32              run the finals for the top N teams
  leaderboard                  print / publish the leaderboard
  serve                        web app (signup, upload, status, leaderboard)
"""
from __future__ import annotations

import argparse
import logging
import random
import secrets
import sys
import time
from pathlib import Path

from .config import load_config
from .match import Entry, mbb_per_hand, run_table
from .submissions import HOUSE_DIR, SubmissionError, accept, house_entries, process_pending


def _bot_entry(spec: str, i: int) -> Entry:
    if spec.startswith("house:"):
        name = spec.split(":", 1)[1]
        return Entry(f"house:{name}#{i}", str(HOUSE_DIR / name))
    p = Path(spec)
    if not (p / "bot.py").exists():
        sys.exit(f"{spec}: no bot.py in that folder")
    return Entry(f"{p.resolve().name}#{i}", str(p))


def cmd_play(cfg, a):
    n = a.players or cfg.game.players
    cfg.game.players = n
    if a.network:
        sys.exit("bots never get network access")
    entries = [_bot_entry(s, i) for i, s in enumerate(a.bots)]
    if len(entries) > n:
        sys.exit(f"at most {n} bots at a {n}-seat table")
    fill = house_entries(n - len(entries))
    for e in fill:
        e.scored = True
    entries += fill
    seed = a.seed if a.seed is not None else secrets.randbits(63)
    print(f"{n}-max NLHE, blinds {cfg.game.small_blind}/{cfg.game.big_blind}, stacks {cfg.game.starting_stack}, "
          f"{a.deals} deals x {n} seat rotations = {a.deals * n} hands, seed {seed}")
    t0 = time.time()

    def progress(d, total):
        if d == total or d % max(1, total // 10) == 0:
            print(f"  {d}/{total} hands ({time.time() - t0:.0f}s)", file=sys.stderr)

    res = run_table(cfg, entries, a.deals, seed, Path(a.log) if a.log else None, progress)
    print(f"\n{'bot':28} {'mbb/hand':>10} {'±95%':>8} {'vpip':>6} {'pfr':>6} {'timeouts':>8} {'invalid':>7} {'crashes':>7}")
    for b in sorted(res["bots"], key=lambda b: -b["chips"]):
        G = b["groups"]
        ci = ""
        if G > 1:
            m = b["group_sum"] / G
            var = max(0.0, (b["group_sumsq"] / G - m * m) * G / (G - 1))
            ci = f"{1.96 * (var / G) ** 0.5 / n / cfg.game.big_blind * 1000:.0f}"
        st = b["stats"]
        print(f"{b['name']:28} {mbb_per_hand(b['chips'], b['hands'], cfg.game.big_blind):>+10.1f} {ci:>8} "
              f"{b['vpip'] / b['hands']:>6.0%} {b['pfr'] / b['hands']:>6.0%} {st['timeouts']:>8} {st['invalid']:>7} {st['crashes']:>7}"
              + (f"   benched: {b['benched']}" if b["benched"] else ""))
    for b in res["bots"]:
        if b["stderr_tail"].strip() and not b["name"].startswith("house:"):
            print(f"\n--- stderr of {b['name']} (last 1500 chars) ---\n{b['stderr_tail'][-1500:]}")
    if a.log:
        print(f"\nHand histories and stderr written to {a.log}/")


def cmd_set_mail(a):
    import getpass
    import json
    import os
    path = a.config or os.environ.get("LEAGUE_CONFIG")
    if not path:
        raise SystemExit("set-mail needs --config /srv/league/config.json")
    key = getpass.getpass(f"Paste the SMTP key/password for {a.host} (it won't show), then press Enter: ").strip()
    if not key:
        raise SystemExit("No key entered; nothing changed.")
    data = json.loads(open(path).read())
    mail = data.setdefault("mail", {})
    if a.old_as_fallback and mail.get("host") and mail.get("host") != a.host:
        mail.update({"fallback_host": mail["host"], "fallback_port": mail.get("port", 465),
                     "fallback_username": mail.get("username", ""), "fallback_password": mail.get("password", "")})
        print(f"Kept {mail['host']} as the fallback sender.")
    mail.update({"host": a.host, "port": a.port, "username": a.username, "password": key})
    if a.public_registration:
        data["public_registration"] = True
    tmp = path + ".tmp"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)
    print("Saved. Restart the site with: sudo systemctl restart league-web")
    if a.public_registration:
        print("The /register signup page will be open after the restart.")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m league", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", help="JSON config file (see league/config.py)")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("play", help="local simulator")
    p.add_argument("bots", nargs="+", help="bot folders, or house:starter / house:call / house:random")
    p.add_argument("--deals", type=int, default=50)
    p.add_argument("--players", type=int)
    p.add_argument("--seed", type=int)
    p.add_argument("--log", help="folder for hand histories and stderr")
    p.add_argument("--network", action="store_true", help=argparse.SUPPRESS)

    p = sub.add_parser("register")
    p.add_argument("name")
    p.add_argument("--school", default="")
    p.add_argument("--contact", default="")

    p = sub.add_parser("import-signups")
    p.add_argument("csv", help="CSV export of the signup form responses")
    p.add_argument("--out", default="tokens.csv", help="where to write team, email, token")
    p.add_argument("--email", action="store_true", help="email each new team its token (mail settings needed)")
    p.add_argument("--reissue", action="store_true", help="also re-issue tokens for rows imported before")

    p = sub.add_parser("add-team", help="add a team by hand (any email, e.g. a recent grad) and email its token")
    p.add_argument("team_name")
    p.add_argument("--email", required=True, help="contact email; the token goes here")
    p.add_argument("--name", default="", help="contact's full name")
    p.add_argument("--school", default="")
    p.add_argument("--teammate-name", default="")
    p.add_argument("--teammate-email", default="")
    p.add_argument("--teammate-school", default="")
    p.add_argument("--no-email", action="store_true", help="only print the token, don't email it")
    p.add_argument("--exhibition", action="store_true", help="unranked: plays and shows on the board, no rank or finals spot")

    p = sub.add_parser("token")
    p.add_argument("team_id", type=int)
    p.add_argument("--email", action="store_true", help="email the new token to the team without showing it")

    for name, hlp in (("unsubscribe", "team asked to stop emails (e.g. replied 'unsubscribe')"),
                      ("withdraw", "take a team out: bot stops playing, off the board, no emails"),
                      ("reinstate", "undo withdraw/unsubscribe"),
                      ("leave-link", "print a team's unsubscribe/withdraw link")):
        p = sub.add_parser(name, help=hlp)
        p.add_argument("team_id", type=int)
    p = sub.add_parser("no-finals", help="keep a team ranked but out of the finals cut (e.g. non-student teams)")
    p.add_argument("team_id", type=int)
    p.add_argument("--off", action="store_true", help="put the team back in the running for the finals")
    p = sub.add_parser("optouts", help="teams that stopped emails or withdrew")
    p = sub.add_parser("claim-link", help="one-time link that shows a team a new token on screen (no token in any email)")
    p.add_argument("team_id", type=int)
    p.add_argument("--hours", type=float, default=48)

    p = sub.add_parser("notify-test", help="send a test signup notice to notify_email")

    p = sub.add_parser("test-email")
    p.add_argument("address")

    p = sub.add_parser("set-mail", help="set the email sender: asks for the SMTP key (input hidden) "
                                         "and saves it in the config file")
    p.add_argument("--host", default="smtp.resend.com")
    p.add_argument("--username", default="resend")
    p.add_argument("--port", type=int, default=465, help="465 = SSL, 587 = STARTTLS (Brevo: 587)")
    p.add_argument("--old-as-fallback", action="store_true",
                   help="keep the current sender as the fallback when switching to a new one")
    p.add_argument("--public-registration", action="store_true",
                   help="also open the /register signup page")

    p = sub.add_parser("submit")
    p.add_argument("token")
    p.add_argument("zip")

    p = sub.add_parser("worker")
    p.add_argument("--once", action="store_true")

    for name in ("nightly", "finals"):
        p = sub.add_parser(name)
        p.add_argument("--rounds", type=int)
        p.add_argument("--deals", type=int)
        p.add_argument("--workers", type=int)
        p.add_argument("--seed", type=int)
        p.add_argument("--label", default=name)
        if name == "finals":
            p.add_argument("--top", type=int, default=32)
            p.add_argument("--from-label", default="nightly")

    p = sub.add_parser("results-email", help="daily results email for a night (dry run unless --send or --auto)")
    p.add_argument("--night", type=int, help="night id (default: latest finished)")
    p.add_argument("--send", action="store_true", help="send now")
    p.add_argument("--auto", action="store_true", help="what the 9 AM timer runs: sends only if results_email_auto is on")
    p.add_argument("--only", type=int, nargs="*", help="only these team ids")
    p = sub.add_parser("export-logs", help="write the public hand-log zip for a night (download button on the leaderboard)")
    p.add_argument("night", type=int)
    p = sub.add_parser("leaderboard")
    p.add_argument("--label", default="nightly")
    p.add_argument("--publish", help="folder to write leaderboard HTML/JSON")

    p = sub.add_parser("stats", help="visits, signups and uploads by source (same as /stats)")
    p.add_argument("--days", type=int, default=30)

    p = sub.add_parser("serve")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8080)

    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO if a.verbose or a.cmd in ("nightly", "finals", "worker", "serve") else logging.WARNING,
                        format="%(asctime)s %(name)s %(message)s")
    cfg = load_config(a.config)

    if a.cmd == "play":
        return cmd_play(cfg, a)
    if a.cmd == "set-mail":
        return cmd_set_mail(a)

    from .mailer import send_token_email
    from .store import Store
    store = Store(cfg.data)
    if a.cmd == "register":
        team_id, token = store.create_team(a.name, a.school, a.contact)
        print(f"team {team_id} '{a.name}' token: {token}")
    elif a.cmd == "add-team":
        if store.team_by_contact(a.email):
            raise SystemExit(f"{a.email} is already on a team; use: token TEAM_ID --email")
        if store.name_taken(a.team_name):
            raise SystemExit(f"team name '{a.team_name}' is taken")
        members = [{"name": a.name, "email": a.email, "school": a.school}]
        if a.teammate_email or a.teammate_name:
            members.append({"name": a.teammate_name, "email": a.teammate_email, "school": a.teammate_school})
        schools = " / ".join(sorted({m["school"] for m in members if m["school"]}))
        res = store.upsert_team_from_signup("manual:" + a.email.lower(), a.team_name, schools, a.email, members)
        if a.exhibition:
            store.set_exhibition(res["team_id"], True)
        print(f"team {res['team_id']} '{res['team_name']}' added" + (" (exhibition)" if a.exhibition else ""))
        if a.no_email:
            print(f"token: {res['token']}")
        else:
            sent, err = send_token_email(cfg, store, res["team_id"], res["token"])
            print(f"token emailed to {a.email}" if sent else f"email failed ({err}); token: {res['token']}")
    elif a.cmd == "notify-test":
        from .mailer import send_signup_notice
        ok, err = send_signup_notice(cfg, store, 0, "test", test=True)
        print(f"test notice sent to {cfg.notify_email}" if ok else f"not sent: {err}")
    elif a.cmd == "import-signups":
        import csv
        rows = list(csv.DictReader(open(a.csv, newline="", encoding="utf-8-sig")))

        def col(row, *words, exclude="teammate"):
            for k, v in row.items():
                lk = (k or "").lower()
                if all(w in lk for w in words) and (exclude is None or exclude not in lk):
                    return (v or "").strip()
            return ""

        with open(a.out, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["team_id", "team_name", "email", "teammate_email", "token", "existing"])
            for row in rows:
                email = col(row, "email")
                if not email:
                    continue
                members = [{"name": col(row, "full name"), "email": email, "school": col(row, "school")}]
                t_email = col(row, "teammate", "email", exclude=None)
                if t_email or col(row, "teammate", "name", exclude=None):
                    members.append({"name": col(row, "teammate", "name", exclude=None), "email": t_email,
                                    "school": col(row, "teammate", "school", exclude=None)})
                members[0]["linkedin"] = col(row, "linkedin")
                members[0]["links"] = col(row, "other links")
                if len(members) > 1:
                    members[1]["linkedin"] = col(row, "teammate", "linkedin", exclude=None)
                    members[1]["links"] = col(row, "teammate", "other links", exclude=None)
                schools = " / ".join(sorted({m["school"] for m in members if m["school"]}))
                ext = "csv:" + (col(row, "timestamp") + "|" + email).lower()
                if store.team_by_contact(email) and not a.reissue:
                    print(f"skip  {email} (already has a team)")
                    continue
                r = store.upsert_team_from_signup(ext, col(row, "team name"), schools, email, members)
                sent = ""
                if a.email:
                    ok, err = send_token_email(cfg, store, r["team_id"], r["token"], existing=r["existing"])
                    sent = "emailed" if ok else f"NOT emailed: {err}"
                w.writerow([r["team_id"], r["team_name"], email, t_email, r["token"], r["existing"]])
                print(f"team {r['team_id']:>4} {r['team_name']:30} {email}{' (re-issued)' if r['existing'] else ''} {sent}")
        print(f"tokens written to {a.out} (keep it private)")
    elif a.cmd == "token":
        team = store.team(a.team_id)
        if not team:
            sys.exit("no such team")
        token = store.rotate_token(a.team_id)
        if a.email:
            # Email-only: the token goes straight to the team and is never shown on screen.
            ok, err = send_token_email(cfg, store, a.team_id, token, existing=True)
            print(f"team {a.team_id} '{team['name']}': new token emailed to {team['contact']}" if ok
                  else f"team {a.team_id}: new token NOT emailed ({err}). Run this again once mail works.")
        else:
            print(f"team {a.team_id} '{team['name']}' new token: {token}")
    elif a.cmd in ("unsubscribe", "withdraw", "reinstate", "leave-link"):
        team = store.team(a.team_id)
        if not team:
            sys.exit("no such team")
        if a.cmd == "leave-link":
            from .mailer import leave_url
            print(leave_url(cfg, store, a.team_id))
        else:
            {"unsubscribe": store.set_email_optout, "withdraw": store.withdraw, "reinstate": store.reinstate}[a.cmd](a.team_id)
            t = store.team(a.team_id)
            print(f"team {a.team_id} '{t['name']}': withdrawn={t['disabled']} no_emails={t['email_optout']}")
    elif a.cmd == "no-finals":
        team = store.team(a.team_id)
        if not team:
            sys.exit("no such team")
        store.set_no_finals(a.team_id, not a.off)
        print(f"team {a.team_id} '{team['name']}': " + ("can make the finals again" if a.off else "ranked, but left out of the finals cut"))
    elif a.cmd == "claim-link":
        team = store.team(a.team_id)
        if not team:
            sys.exit("no such team")
        code = store.make_claim(a.team_id, a.hours)
        print(f"team {a.team_id} '{team['name']}' ({team['contact']}): {cfg.public_url}/claim?c={code}")
        print(f"Works once, for {a.hours:g} hours. Opening it gives the team a new token; the old one stops working.")
    elif a.cmd == "optouts":
        rows = store.optouts()
        for t in rows:
            print(f"{t['id']:>4}  {'withdrawn' if t['disabled'] else 'no emails':<9}  {t['name']}  ({t['school']}, {t['contact']})")
        print(f"{len(rows)} team(s)")
    elif a.cmd == "test-email":
        from .mailer import render_token_email, send
        subj, text, body = render_token_email(cfg, "Golden Bears", ["Ann", "Bo"], "EXAMPLE-not-a-real-token")
        send(cfg, a.address, "[TEST] " + subj, text, body)
        print(f"sent a sample to {a.address}")
    elif a.cmd == "submit":
        team = store.team_by_token(a.token)
        if not team:
            sys.exit("unknown token")
        try:
            sid = accept(store, cfg, team["id"], Path(a.zip).read_bytes())
        except SubmissionError as e:
            sys.exit(f"refused: {e}")
        print(f"submission {sid} queued; run `python -m league worker --once` to check it")
    elif a.cmd == "worker":
        while True:
            n = process_pending(store, cfg)
            if a.once:
                print(f"checked {n} submission(s)")
                break
            time.sleep(10)
    elif a.cmd in ("nightly", "finals"):
        from .leaderboard import compute, publish
        from .nightly import run_night
        team_ids = None
        if a.cmd == "finals":
            board = compute(store, a.from_label, cfg.nightly.rank_window_nights, cfg.game.big_blind)  # finals window (3 nights), not the public board's
            skip = store.no_finals_ids()
            team_ids = [r["team_id"] for r in board["rows"] if r.get("rank") and r["team_id"] not in skip][: a.top]  # exhibition and no-finals teams sit out
            print(f"finals for {len(team_ids)} teams")
        nid = run_night(store, cfg, a.label, a.rounds, a.deals, team_ids, a.seed, a.workers)
        if nid:
            publish(store, cfg.data / "public", a.label, cfg.nightly.board_window_nights if a.cmd == "nightly" else 1,
                    cfg.game.big_blind)
            print(f"night {nid} done; leaderboard written to {cfg.data / 'public'}")
            try:
                from .publiclogs import export_night
                print(f"hand logs: {export_night(store, cfg.data, nid)}")
            except Exception as e:   # never let the log export spoil a finished night
                print(f"hand log export failed: {e!r}")
    elif a.cmd == "results-email":
        from .results_email import run
        print(run(store, cfg, a.night, a.send, a.auto, a.only))
    elif a.cmd == "export-logs":
        from .publiclogs import export_night
        print(export_night(store, cfg.data, a.night))
    elif a.cmd == "leaderboard":
        from .leaderboard import compute, publish
        window = cfg.nightly.board_window_nights
        board = publish(store, Path(a.publish), a.label, window, cfg.game.big_blind) if a.publish else \
            compute(store, a.label, window, cfg.game.big_blind)
        print(f"{'#':>3} {'team':24} {'school':16} {'mbb/hand':>10} {'±95%':>7} {'hands':>8}")
        for r in board["rows"]:
            print(f"{r['rank']:>3} {r['team'][:24]:24} {(r['school'] or '')[:16]:16} {r['mbb_per_hand']:>+10.1f} "
                  f"{(r['ci95'] if r['ci95'] is not None else ''):>7} {r['hands']:>8}")
    elif a.cmd == "stats":
        from .analytics import Analytics
        s = Analytics(store).summary(a.days)
        print(f"Last {a.days} days")
        print(f"{'source':20} {'visited':>8} {'signup pg':>10} {'signed up':>10} {'uploaded':>9}")
        for f in s["funnel"]:
            print(f"{f[0][:20]:20} {f[1]:>8} {f[2]:>10} {f[3]:>10} {f[4]:>9}")
        print()
        for d in s["per_day"]:
            print(f"{d['day']}  visitors {d['visitors']:>4}  views {d['views']:>5}  signups {d['signups']:>3}  "
                  f"first uploads {d['uploads']:>3}")
    elif a.cmd == "serve":
        import uvicorn
        from .web import create_app
        uvicorn.run(create_app(cfg), host=a.host, port=a.port)
