"""Tee an eval run's stdout/stderr into logs/<timestamp>_<name>.log so every run leaves a record,
however it was launched (terminal, background job, CI)."""
import re
import sys
from datetime import datetime
from pathlib import Path

LOG_DIR = Path(__file__).resolve().parent.parent / "logs"
_SECRET = [(re.compile(r"(://[^:/@\s]+:)[^@\s]+@"), r"\1***@"),
           (re.compile(r"(?i)\b(password|pwd|api[_-]?key|token)=[^&\s]+"), r"\1=***")]


def redact(text: str) -> str:
    for pattern, repl in _SECRET:
        text = pattern.sub(repl, text)
    return text


class _Tee:
    def __init__(self, stream, fh):
        self._stream, self._fh = stream, fh

    def write(self, s):
        self._stream.write(s)
        try:
            self._fh.write(redact(s))
        except ValueError:  # log file already closed at interpreter shutdown
            pass
        return len(s)

    def flush(self):
        self._stream.flush()
        try:
            self._fh.flush()
        except ValueError:
            pass

    def __getattr__(self, name):  # encoding, isatty, ... come from the real stream
        return getattr(self._stream, name)


def tee_to_log(name: str, directory: Path | None = None) -> Path:
    directory = directory or LOG_DIR
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{datetime.now():%Y-%m-%d_%H%M%S}_{name}.log"
    fh = path.open("a", encoding="utf-8", buffering=1)
    fh.write(f"# {name} started {datetime.now().isoformat(timespec='seconds')}\n# command: {redact(' '.join(sys.argv))}\n\n")
    sys.stdout, sys.stderr = _Tee(sys.stdout, fh), _Tee(sys.stderr, fh)
    return path
