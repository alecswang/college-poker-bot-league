"""Public list of schools with at least one team, for the "Teams from" row on pokerbotleague.com.
School names only, no people. Names are tidied by email domain where we know the school,
so "Berkeley", "UCB" and "University of California, Berkeley" all show as "UC Berkeley"."""
from __future__ import annotations

import json
from collections import Counter

DOMAIN_NAMES = {
    "berkeley.edu": "UC Berkeley", "stanford.edu": "Stanford", "mit.edu": "MIT", "harvard.edu": "Harvard",
    "princeton.edu": "Princeton", "yale.edu": "Yale", "columbia.edu": "Columbia", "upenn.edu": "Penn",
    "cornell.edu": "Cornell", "brown.edu": "Brown", "dartmouth.edu": "Dartmouth", "uchicago.edu": "UChicago",
    "cmu.edu": "Carnegie Mellon", "andrew.cmu.edu": "Carnegie Mellon", "caltech.edu": "Caltech",
    "ucla.edu": "UCLA", "g.ucla.edu": "UCLA", "ucsd.edu": "UC San Diego", "uci.edu": "UC Irvine",
    "ucdavis.edu": "UC Davis", "ucsb.edu": "UC Santa Barbara", "ucsc.edu": "UC Santa Cruz", "usc.edu": "USC",
    "umich.edu": "Michigan", "illinois.edu": "UIUC", "gatech.edu": "Georgia Tech", "utexas.edu": "UT Austin",
    "uw.edu": "UW", "washington.edu": "UW", "nyu.edu": "NYU", "duke.edu": "Duke", "northwestern.edu": "Northwestern",
    "jhu.edu": "Johns Hopkins", "rice.edu": "Rice", "virginia.edu": "UVA", "wisc.edu": "Wisconsin",
    "purdue.edu": "Purdue", "umd.edu": "Maryland", "uwaterloo.ca": "Waterloo", "utoronto.ca": "Toronto",
    "mail.utoronto.ca": "Toronto", "mcgill.ca": "McGill", "ubc.ca": "UBC", "bu.edu": "Boston University",
    "georgetown.edu": "Georgetown", "vanderbilt.edu": "Vanderbilt", "nd.edu": "Notre Dame", "wustl.edu": "WashU",
    "umn.edu": "Minnesota", "psu.edu": "Penn State", "osu.edu": "Ohio State", "rutgers.edu": "Rutgers",
}


def _school_of(member: dict) -> str:
    dom = (member.get("email") or "").rsplit("@", 1)[-1].lower()
    for d, name in DOMAIN_NAMES.items():
        if dom == d or dom.endswith("." + d):
            return name
    return " ".join((member.get("school") or "").split())[:40]


def schools(store) -> list[dict]:
    """[{name, teams}] for teams that aren't disabled, most teams first."""
    count = Counter()
    for t in store.teams():
        if t["disabled"] or ("exhibition" in t.keys() and t["exhibition"]):
            continue
        members = json.loads(t["members"] or "[]") if "members" in t.keys() else []
        names = {_school_of(m) for m in members} - {""}
        if not names and t["school"]:
            names = {" ".join(t["school"].split())[:40]}
        for n in names:
            count[n] += 1
    return [{"name": n, "teams": c} for n, c in sorted(count.items(), key=lambda kv: (-kv[1], kv[0].lower()))]
