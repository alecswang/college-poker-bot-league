"""Submission intake: safe unzip, layout checks, and a smoke test against house bots."""
from __future__ import annotations

import hashlib
import io
import shutil
import stat
import time
import zipfile
from pathlib import Path, PurePosixPath

from .config import Config
from .match import Entry, run_table
from .store import Store

HOUSE_DIR = Path(__file__).parent / "house_bots"


class SubmissionError(Exception):
    pass


def house_entries(n: int) -> list[Entry]:
    names = ["call", "random", "starter"]
    return [Entry(f"house:{names[i % len(names)]}#{i}", str(HOUSE_DIR / names[i % len(names)]), scored=False)
            for i in range(n)]


def accept(store: Store, cfg: Config, team_id: int, data: bytes) -> int:
    sc = cfg.submission
    if sc.closes_at:
        from datetime import datetime
        if time.time() > datetime.fromisoformat(sc.closes_at).timestamp():
            raise SubmissionError("submissions are closed")
    if len(data) > sc.max_zip_bytes:
        raise SubmissionError(f"zip is larger than {sc.max_zip_bytes // (1024 * 1024)} MB")
    wait = sc.min_seconds_between - (time.time() - store.last_submission_time(team_id))
    if wait > 0:
        raise SubmissionError(f"one submission per {sc.min_seconds_between // 60} minutes; try again in {int(wait)} s")
    if sc.max_per_day:
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo
        now = datetime.now(ZoneInfo("America/Los_Angeles"))
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        if store.submissions_since(team_id, midnight.timestamp()) >= sc.max_per_day:
            raise SubmissionError(f"you've used today's {sc.max_per_day} uploads. "
                                  f"You can upload again after midnight Pacific")
    _inspect_zip(cfg, data)  # fail fast on obviously broken uploads
    sub_id = store.add_submission(team_id, hashlib.sha256(data).hexdigest())
    d = sub_dir(cfg, team_id, sub_id)
    d.mkdir(parents=True, exist_ok=True)
    (d / "upload.zip").write_bytes(data)
    store.update_submission(sub_id, path=str(d))
    return sub_id


def sub_dir(cfg: Config, team_id: int, sub_id: int) -> Path:
    return cfg.data / "submissions" / str(team_id) / str(sub_id)


SOURCE_SUFFIXES = (".c", ".cc", ".cpp", ".cxx", ".c++", ".h", ".hh", ".hpp", ".hxx", ".rs", ".go", ".zig",
                   ".f", ".for", ".f77", ".f90", ".f95", ".f03", ".f08", ".nim", ".swift", ".pyx", ".pxd", ".d",
                   ".m", ".mm", ".cu", ".cuh", ".hs", ".ml", ".jl", ".cr", ".odin", ".v", ".pas", ".ada", ".adb",
                   ".ads", ".asm", ".s")
_MACHO = (b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe")


def is_compiled(head: bytes, name: str = "") -> bool:
    """Native code (a shared library, object file or program) judged by its first bytes: ELF (Linux),
    Mach-O (macOS) or PE (Windows)."""
    if head[:4] == b"\x7fELF" or head[:4] in _MACHO:
        return True
    if head[:4] == b"\xca\xfe\xba\xbe":          # macOS universal binary (Java class files share it)
        return not name.lower().endswith(".class")
    if head[:2] == b"MZ" and len(head) >= 64:
        off = int.from_bytes(head[60:64], "little")
        return off + 4 <= len(head) and head[off:off + 4] == b"PE\0\0"
    return False


def _check_compiled(zf: zipfile.ZipFile, infos) -> None:
    """Compiled libraries are allowed only when their source code ships in the same zip (any language)."""
    compiled, has_source = [], False
    for i in infos:
        name = i.filename.replace("\\", "/")
        if name.startswith("__MACOSX/"):
            continue
        if name.lower().endswith(SOURCE_SUFFIXES):
            has_source = True
            continue
        if i.file_size < 4:
            continue
        with zf.open(i) as f:
            head = f.read(4096)
        if is_compiled(head, name):
            compiled.append(name)
    if compiled and not has_source:
        shown = ", ".join(compiled[:3]) + (f" and {len(compiled) - 3} more" if len(compiled) > 3 else "")
        raise SubmissionError(f"this zip has a compiled file ({shown}) but no source code. Compiled libraries are "
                              "allowed only with their source code in the same zip. Add the source and upload again.")


def _inspect_zip(cfg: Config, data: bytes) -> tuple[list[zipfile.ZipInfo], str]:
    sc = cfg.submission
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise SubmissionError("not a valid zip file")
    infos = [i for i in zf.infolist() if not i.is_dir()]
    if len(infos) > sc.max_files:
        raise SubmissionError(f"too many files (max {sc.max_files})")
    if sum(i.file_size for i in infos) > sc.max_unzipped_bytes:
        raise SubmissionError(f"unzipped size is over {sc.max_unzipped_bytes // (1024 * 1024)} MB")
    names = []
    for i in infos:
        p = PurePosixPath(i.filename.replace("\\", "/"))
        if p.is_absolute() or ".." in p.parts or i.filename.startswith("/"):
            raise SubmissionError(f"unsafe path in zip: {i.filename}")
        mode = (i.external_attr >> 16) & 0o170000
        if mode == stat.S_IFLNK:
            raise SubmissionError(f"symlinks are not allowed: {i.filename}")
        if p.parts and p.parts[0] in ("__MACOSX",):
            continue
        names.append(str(p))
    _check_compiled(zf, infos)
    # bot.py at the top, or inside exactly one top-level folder
    if "bot.py" in names:
        prefix = ""
    else:
        tops = {n.split("/", 1)[0] for n in names}
        if len(tops) == 1 and f"{next(iter(tops))}/bot.py" in names:
            prefix = next(iter(tops)) + "/"
        else:
            raise SubmissionError("zip must contain bot.py at the top level (or inside one folder)")
    return infos, prefix


def extract(cfg: Config, data: bytes, dest: Path) -> None:
    infos, prefix = _inspect_zip(cfg, data)
    zf = zipfile.ZipFile(io.BytesIO(data))
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    root = dest.resolve()
    for i in infos:
        name = i.filename.replace("\\", "/")
        if name.startswith("__MACOSX/") or not name.startswith(prefix):
            continue
        rel = name[len(prefix):]
        if not rel:
            continue
        target = (dest / rel).resolve()
        if root not in target.parents:
            raise SubmissionError(f"unsafe path in zip: {name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(i) as src, open(target, "wb") as out:
            shutil.copyfileobj(src, out)
        target.chmod(0o644)
    for d in [dest, *[p for p in dest.rglob("*") if p.is_dir()]]:
        d.chmod(0o755)


def check(store: Store, cfg: Config, sub_id: int) -> dict:
    """Unzip and smoke-test one submission; activate it if it passes."""
    sub = store.submission(sub_id)
    d = Path(sub["path"])
    store.update_submission(sub_id, status="checking")
    report: dict = {"checked_at": time.time()}
    try:
        extract(cfg, (d / "upload.zip").read_bytes(), d / "bot")
    except SubmissionError as e:
        report.update(ok=False, error=str(e))
        store.update_submission(sub_id, status="failed", report=report)
        return report

    n = cfg.game.players
    entries = [Entry("you", str(d / "bot"), scored=True, submission_id=sub_id)] + house_entries(n - 1)
    res = run_table(cfg, entries, deals=cfg.submission.smoke_deals, seed=sub_id, log_dir=d / "smoke")
    me = res["bots"][0]
    st = me["stats"]
    problems = []
    if me["benched"]:
        problems.append(f"benched: {me['benched']}")
    if st["crashes"]:
        problems.append(f"{st['crashes']} crash(es)")
    if st["timeouts"] > cfg.submission.smoke_max_timeouts:
        problems.append(f"{st['timeouts']} timeouts (max {cfg.submission.smoke_max_timeouts})")
    if st["invalid"] > cfg.submission.smoke_max_invalid:
        problems.append(f"{st['invalid']} invalid actions (max {cfg.submission.smoke_max_invalid})")
    report.update(ok=not problems, problems=problems, hands=me["hands"], chips=me["chips"],
                  stats=st, stderr_tail=me["stderr_tail"][-4000:])
    if problems:
        store.update_submission(sub_id, status="failed", report=report)
    else:
        store.update_submission(sub_id, report=report)
        store.activate_submission(sub_id)
    return report


def process_pending(store: Store, cfg: Config) -> int:
    from .sandbox import healthy
    ok, why = healthy(cfg)
    if not ok:
        import logging
        logging.getLogger("league.submissions").error("sandbox not ready, leaving uploads pending: %s", why)
        return 0
    n = 0
    for sub in store.pending_submissions():
        check(store, cfg, sub["id"])
        n += 1
    return n
