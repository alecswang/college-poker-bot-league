"""A running bot process that speaks the JSON-lines protocol over stdin/stdout.

Faults never raise into the match: a crashed, slow or broken bot just stops answering and the
engine substitutes check/fold. Everything is counted in `stats` for the bot's match report.
"""
from __future__ import annotations

import json
import os
import selectors
import shutil
import subprocess
import tempfile
import threading
import time
from collections import deque
from pathlib import Path

from .config import Config
from .sandbox import bot_command


def _reject_constant(name: str):
    raise ValueError(f"{name} is not allowed")


class BotProcess:
    def __init__(self, cfg: Config, bot_dir: Path, name: str, time_bank_s: float):
        self.cfg = cfg
        self.bot_dir = Path(bot_dir)
        self.name = name
        self.time_bank = time_bank_s
        self.proc: subprocess.Popen | None = None
        self.container: str | None = None
        self.workdir: str | None = None
        self._buf = b""
        self._stderr = deque()
        self._stderr_len = 0
        self._stderr_lock = threading.Lock()
        self._req = 0
        self.restarts = 0
        self.auto = False          # True once the bot is benched for the rest of the match
        self.auto_reason = ""
        self.stats = {"decisions": 0, "timeouts": 0, "invalid": 0, "crashes": 0,
                      "think_ms_total": 0.0, "think_ms_max": 0.0}
        self._start_msg: dict | None = None
        self._bank_out = False

    # ---------- lifecycle ----------
    def start(self, start_msg: dict) -> bool:
        self._start_msg = start_msg
        if self._spawn():
            return True
        self.stats["crashes"] += 1
        self._cleanup()
        self._bench("failed to start")
        return False

    def restart_fresh(self, start_msg: dict, time_bank_s: float | None = None) -> None:
        """Stop the bot and start a brand-new process (a fresh container in docker mode) with
        `start_msg`. Used between seat-rotation passes so nothing a bot saw in one pass (boards,
        showdowns) can carry over to the replays of the same deals. Each pass gets a fresh time
        bank (`time_bank_s`), so think time cannot carry a signal from one pass to the next.
        Stats, restarts and a bench carry over, so a benched bot stays benched for the match."""
        if time_bank_s is not None:
            self.time_bank = time_bank_s
            self._bank_out = False
        if self.auto:
            return
        self.close()
        self._start_msg = start_msg
        if not self._spawn():
            self._cleanup()
            self._crashed()

    def _spawn(self) -> bool:
        lim = self.cfg.limits
        src = self.bot_dir
        if self.cfg.sandbox.mode != "docker":
            # run from a private copy so a bot cannot modify its stored submission
            self.workdir = tempfile.mkdtemp(prefix="bot-")
            dst = Path(self.workdir) / "bot"
            shutil.copytree(src, dst, symlinks=False)
            src = dst
        argv, cwd, self.container = bot_command(self.cfg, src)
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PYTHONDONTWRITEBYTECODE": "1",
               "PYTHONUNBUFFERED": "1", "HOME": cwd or "/tmp", "LANG": "C.UTF-8"}
        try:
            self.proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        except OSError as e:
            self._log_stderr(f"[engine] could not start bot: {e}\n".encode())
            self._bench("could not start")
            return False
        self._buf = b""
        threading.Thread(target=self._drain_stderr, args=(self.proc,), daemon=True).start()
        os.set_blocking(self.proc.stdout.fileno(), False)
        os.set_blocking(self.proc.stdin.fileno(), False)
        self._discarding = False
        status, reply = self._request(dict(self._start_msg, type="start"), lim.startup_timeout_s)
        if status == "ok" and reply.get("ready"):
            return True
        self._log_stderr(f"[engine] bot did not answer the start message with {{\"ready\": true}} ({status})\n".encode())
        self._kill()
        return False

    def close(self):
        p = self.proc
        if p and p.poll() is None:
            try:
                self._write({"type": "end"})
                p.stdin.close()
            except Exception:
                pass
            try:
                p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._kill()
        self._cleanup()

    def _kill(self):
        if self.container:
            subprocess.run(["docker", "kill", self.container], capture_output=True)
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass

    def _cleanup(self):
        if self.workdir:
            shutil.rmtree(self.workdir, ignore_errors=True)
            self.workdir = None

    # ---------- messaging ----------
    def notify(self, msg: dict):
        """Fire-and-forget message (hand_start, hand_end)."""
        if self.auto or not self.proc:
            return
        if not self._write(msg):
            self._crashed()

    def act(self, req: dict) -> dict | None:
        """Ask for a decision; None means 'substitute check/fold'."""
        if self.auto or not self.proc:
            return None
        lim = self.cfg.limits
        timeout = min(lim.action_timeout_ms / 1000.0, max(self.time_bank, 0.0))
        if timeout <= 0.0:
            if not self._bank_out:
                self._bank_out = True
                self._log_stderr(b"[engine] time bank used up; engine checks/folds for the rest of this pass\n")
            return None
        t0 = time.monotonic()
        status, reply = self._request(dict(req, type="act", time_bank_ms=int(self.time_bank * 1000)), timeout)
        dt = time.monotonic() - t0
        self.time_bank -= dt
        self.stats["decisions"] += 1
        self.stats["think_ms_total"] += dt * 1000
        self.stats["think_ms_max"] = max(self.stats["think_ms_max"], dt * 1000)
        if status == "dead":
            self._crashed()
            return None
        if status == "timeout":
            self._fault("timeouts")
            return None
        if status == "bad" or "action" not in reply:
            self._fault("invalid")
            return None
        return reply

    def note_invalid(self):
        self._fault("invalid")

    def _write(self, msg: dict, timeout: float = 2.0) -> bool:
        """Non-blocking write with a deadline, so a bot that stops reading its input cannot
        stall the table. Returns False if the bot is dead or would not take the message."""
        data = (json.dumps(msg, separators=(",", ":")) + "\n").encode()
        try:
            fd = self.proc.stdin.fileno()
        except (ValueError, OSError):
            return False
        deadline = time.monotonic() + timeout
        sel = selectors.DefaultSelector()
        try:
            sel.register(fd, selectors.EVENT_WRITE)
            while data:
                left = deadline - time.monotonic()
                if left <= 0 or not sel.select(left):
                    self._log_stderr(b"[engine] bot stopped reading its input\n")
                    self._kill()
                    return False
                try:
                    k = os.write(fd, data)
                except BlockingIOError:
                    continue
                data = data[k:]
            return True
        except (BrokenPipeError, OSError, ValueError):
            return False
        finally:
            sel.close()

    def _request(self, msg: dict, timeout: float):
        """Send msg and wait for the matching reply. Returns (status, obj):
        status is "ok", "timeout", "dead" or "bad" (not valid JSON object)."""
        self._req += 1
        rid = self._req
        msg["id"] = rid
        if not self._write(msg):
            return "dead", None
        deadline = time.monotonic() + timeout
        while True:
            line = self._readline(deadline)
            if line is None:  # timeout or EOF
                return ("dead" if self.proc.poll() is not None else "timeout"), None
            try:
                obj = json.loads(line, parse_constant=_reject_constant)
            except Exception:  # bad JSON, NaN/Infinity, 4,300+ digit numbers, deep nesting...
                return "bad", None
            if not isinstance(obj, dict):
                return "bad", None
            if obj.get("id") not in (None, rid):
                continue  # late answer to an earlier request: drop it
            return "ok", obj

    def _readline(self, deadline: float) -> bytes | None:
        maxlen = self.cfg.limits.max_output_line_bytes
        fd = self.proc.stdout.fileno()
        sel = selectors.DefaultSelector()
        sel.register(fd, selectors.EVENT_READ)
        try:
            while True:
                nl = self._buf.find(b"\n")
                if nl >= 0 and self._discarding:  # end of an oversized line
                    self._buf = self._buf[nl + 1:]
                    self._discarding = False
                    return b"<line too long>"
                if nl >= 0:
                    line, self._buf = self._buf[:nl], self._buf[nl + 1:]
                    if len(line) > maxlen:
                        return b"<line too long>"
                    if line.strip():
                        return line
                    continue
                if len(self._buf) > maxlen or self._discarding:  # runaway line: drop until newline
                    self._buf = b""
                    self._discarding = True
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                if not sel.select(left):
                    return None
                try:
                    chunk = os.read(fd, 65536)
                except BlockingIOError:
                    continue
                if not chunk:
                    return None  # EOF
                self._buf += chunk
        finally:
            sel.close()

    # ---------- faults ----------
    def _fault(self, kind: str):
        self.stats[kind] += 1
        if self.stats["timeouts"] + self.stats["invalid"] >= self.cfg.limits.max_faults:
            self._bench(f"too many faults ({self.stats['timeouts']} timeouts, {self.stats['invalid']} invalid)")

    def _crashed(self):
        code = self.proc.poll() if self.proc else None
        if code is None and self.proc:
            self._kill()
            code = self.proc.poll()
        self.stats["crashes"] += 1
        self._log_stderr(f"[engine] bot process stopped (exit code {code})\n".encode())
        self._cleanup()
        while self.restarts < self.cfg.limits.max_restarts:
            self.restarts += 1
            self._log_stderr(f"[engine] restarting bot ({self.restarts}/{self.cfg.limits.max_restarts})\n".encode())
            if self._spawn():
                return
            self._cleanup()
        self._bench("crashed")

    def _bench(self, reason: str):
        if self.auto:
            return
        self.auto = True
        self.auto_reason = reason
        self._log_stderr(f"[engine] bot benched for rest of match: {reason}; engine now checks/folds for it\n".encode())
        self._kill()
        self._cleanup()

    # ---------- stderr ----------
    def _drain_stderr(self, proc):
        try:
            for chunk in iter(lambda: proc.stderr.read(4096), b""):
                self._log_stderr(chunk)
        except Exception:
            pass

    def _log_stderr(self, data: bytes):
        keep = self.cfg.limits.stderr_keep_bytes
        with self._stderr_lock:
            self._stderr.append(data)
            self._stderr_len += len(data)
            while self._stderr_len > keep and len(self._stderr) > 1:
                self._stderr_len -= len(self._stderr.popleft())

    def stderr_tail(self) -> str:
        with self._stderr_lock:
            return b"".join(self._stderr)[-self.cfg.limits.stderr_keep_bytes:].decode("utf-8", "replace")
