"""Uploads with a compiled library need its source in the same zip."""
import io
import zipfile

import pytest

from league.config import Config
from league.submissions import SubmissionError, _inspect_zip, is_compiled

ELF = b"\x7fELF\x02\x01\x01" + b"\0" * 120
PE = b"MZ" + b"\0" * 58 + (64).to_bytes(4, "little") + b"PE\0\0" + b"\0" * 60


def _zip(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


BOT = "import ctypes\nprint('hi')\n"


def test_plain_python_bot_passes():
    _inspect_zip(Config(), _zip({"bot.py": BOT, "weights.npy": b"\x93NUMPY" + b"\0" * 50}))


@pytest.mark.parametrize("blob", [ELF, b"\xcf\xfa\xed\xfe" + b"\0" * 60, PE])
def test_compiled_file_without_source_is_refused(blob):
    with pytest.raises(SubmissionError, match=r"compiled file \(mybot/lib/fast.so\) but no source"):
        _inspect_zip(Config(), _zip({"mybot/bot.py": BOT, "mybot/lib/fast.so": blob}))


def test_compiled_file_with_source_passes():
    for src in ("fast.c", "src/fast.cpp", "src/lib.rs", "go/main.go", "fast.zig", "kern.f90", "fast.pyx", "x.nim"):
        _inspect_zip(Config(), _zip({"bot.py": BOT, "fast.so": ELF, src: "int f(){return 1;}"}))


def test_disguised_name_still_caught_and_text_is_not():
    with pytest.raises(SubmissionError):
        _inspect_zip(Config(), _zip({"bot.py": BOT, "data.bin": ELF}))
    assert not is_compiled(b"MZ is how this note starts, it is plain text" + b" " * 40, "notes.txt")
    assert not is_compiled(b"\xca\xfe\xba\xbe\0\0\0\x34", "Thing.class")
