"""Build the command that runs one bot process in a sandbox.

local  : for development and players' laptops. Memory / CPU / file-size limits via prlimit,
         no network via an unprivileged network namespace (unshare -rn) when available.
         It does NOT stop a bot from reading files the engine user can read, so use docker
         (or a throwaway VM) for untrusted code in production.
docker : for the real league. One container per bot per match: no network, read-only root,
         bot code mounted read-only, no capabilities, pids/memory/cpu limits, non-root user.
         Set sandbox.docker_runtime = "runsc" to add gVisor isolation.
"""
from __future__ import annotations

import functools
import shutil
import subprocess
import uuid
from pathlib import Path

from .config import Config


@functools.lru_cache(maxsize=1)
def _unshare_works() -> bool:
    if not shutil.which("unshare"):
        return False
    try:
        return subprocess.run(["unshare", "-rn", "true"], capture_output=True, timeout=5).returncode == 0
    except Exception:
        return False


def bot_command(cfg: Config, bot_dir: Path, *, network: bool = False) -> tuple[list[str], str | None, str | None]:
    """Return (argv, cwd, container_name)."""
    lim = cfg.limits
    bot_dir = Path(bot_dir).resolve()
    if cfg.sandbox.mode == "docker":
        name = f"pokerbot-{uuid.uuid4().hex[:12]}"
        argv = [
            "docker", "run", "--rm", "-i", "--name", name,
            "--network", "none",
            "--read-only", "--tmpfs", "/tmp:rw,size=64m",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--pids-limit", "64",
            "--memory", f"{lim.memory_mb}m", "--memory-swap", f"{lim.memory_mb}m",
            "--cpus", "1",
            "--ulimit", f"cpu={lim.cpu_seconds}",
            "--user", "65534:65534",
            "-v", f"{bot_dir}:/bot:ro", "-w", "/bot",
            "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "PYTHONUNBUFFERED=1",
        ]
        if cfg.sandbox.docker_runtime:
            argv += ["--runtime", cfg.sandbox.docker_runtime]
        argv += [cfg.sandbox.docker_image, "python3", "-E", "-s", "bot.py"]
        return argv, None, name

    argv = []
    if shutil.which("prlimit"):
        argv += [
            "prlimit",
            f"--as={lim.memory_mb * 1024 * 1024}",
            f"--cpu={lim.cpu_seconds}",
            f"--fsize={16 * 1024 * 1024}",
            "--core=0",
            "--",
        ]
    if not network and _unshare_works():
        argv += ["unshare", "-rn", "--"]
    argv += [cfg.sandbox.python, "-E", "-s", "-u", "bot.py"]
    return argv, str(bot_dir), None


def healthy(cfg: Config) -> tuple[bool, str]:
    """Can bots be started at all? Checked before smoke tests and nightly runs, so a broken
    docker daemon never gets blamed on (and scored against) the teams."""
    if cfg.sandbox.mode != "docker":
        return True, ""
    try:
        r = subprocess.run(["docker", "image", "inspect", cfg.sandbox.docker_image],
                           capture_output=True, text=True, timeout=30)
    except Exception as e:
        return False, f"docker not usable: {e}"
    if r.returncode != 0:
        return False, (r.stderr or r.stdout).strip()[:300] or "runner image missing"
    return True, ""
