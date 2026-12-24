"""All tunable settings in one place. Override with a JSON file via LEAGUE_CONFIG=path."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class GameConfig:
    players: int = 6            # seats per table (6-max)
    small_blind: int = 50
    big_blind: int = 100
    starting_stack: int = 10_000  # 100 big blinds, reset every hand


@dataclass
class LimitsConfig:
    action_timeout_ms: int = 1000       # hard cap per decision
    time_bank_s_per_1000_hands: float = 100.0  # total thinking time per match (avg 100 ms per hand)
    startup_timeout_s: float = 10.0     # time to answer the "start" message (load models etc.)
    memory_mb: int = 1024
    cpu_seconds: int = 900              # total CPU per match process
    max_output_line_bytes: int = 64 * 1024
    stderr_keep_bytes: int = 64 * 1024
    max_restarts: int = 2               # crashed bot is restarted this many times per match
    max_faults: int = 50                # after this many timeouts/invalid actions, bot auto-plays rest of match


@dataclass
class SandboxConfig:
    mode: str = "local"                 # "local" (rlimits + no-network namespace) or "docker"
    docker_image: str = "pokerbot-runner:latest"
    docker_runtime: str = ""            # e.g. "runsc" for gVisor
    python: str = sys.executable or "python3"


@dataclass
class NightlyConfig:
    rounds: int = 10              # every bot plays one table per round
    deals_per_table: int = 100    # each deal is replayed once per seat rotation (x players hands)
    workers: int = max(1, (os.cpu_count() or 2))
    rank_window_nights: int = 3   # leaderboard ranks on the last N nights


@dataclass
class SubmissionConfig:
    max_zip_bytes: int = 50 * 1024 * 1024
    max_unzipped_bytes: int = 200 * 1024 * 1024
    max_files: int = 2000
    min_seconds_between: int = 300
    smoke_deals: int = 20
    smoke_max_timeouts: int = 2
    smoke_max_invalid: int = 2
    closes_at: str = ""           # ISO time, e.g. "2027-01-10T23:59:00-08:00"; uploads refused after it


@dataclass
class Config:
    data_dir: str = "data"
    public_registration: bool = False  # off: teams come from the signup form via the admin API
    registration_code: str = ""   # if set (and public registration is on), teams need this code
    admin_token: str = ""         # secret for /api/admin/* (the form script sends it); empty = admin API off
    site_url: str = "https://pokerbotleague.com"
    signup_url: str = "https://docs.google.com/forms/d/e/1FAIpQLSdi8JMDA2ik4-9vwPK_vE-Ps7sT-g4hof765n9TmHNpPSrfYw/viewform"
    game: GameConfig = field(default_factory=GameConfig)
    limits: LimitsConfig = field(default_factory=LimitsConfig)
    sandbox: SandboxConfig = field(default_factory=SandboxConfig)
    nightly: NightlyConfig = field(default_factory=NightlyConfig)
    submission: SubmissionConfig = field(default_factory=SubmissionConfig)

    @property
    def data(self) -> Path:
        return Path(self.data_dir)

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2)


def _merge(obj, values: dict):
    for k, v in values.items():
        cur = getattr(obj, k)
        if hasattr(cur, "__dataclass_fields__"):
            _merge(cur, v)
        else:
            setattr(obj, k, v)


def load_config(path: str | None = None) -> Config:
    cfg = Config()
    path = path or os.environ.get("LEAGUE_CONFIG")
    if path:
        _merge(cfg, json.loads(Path(path).read_text()))
    for env, attr in (("LEAGUE_DATA_DIR", "data_dir"), ("LEAGUE_ADMIN_TOKEN", "admin_token"),
                      ("LEAGUE_REGISTRATION_CODE", "registration_code")):
        if os.environ.get(env):
            setattr(cfg, attr, os.environ[env])
    if os.environ.get("LEAGUE_SANDBOX"):
        cfg.sandbox.mode = os.environ["LEAGUE_SANDBOX"]
    return cfg
