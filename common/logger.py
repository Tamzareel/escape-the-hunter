"""Timestamped logging shared by server, client and bots.

Format: ``HH:MM:SS.mmm | SERVER | INFO | message``.
Call ``setup_logging`` once per process, then ``get_logger("SERVER")`` (or
"CLIENT", "BOT03", ...) anywhere.

A log file never stops the program: it rotates at ``LOG_MAX_BYTES`` (``client.log`` -> ``client.log.1``
... ``.3``), and if it can't be created it falls back to the temp folder, then to stderr; the reason is
logged as a warning wherever the log does end up.
"""
from __future__ import annotations

import logging
import os
import sys
import tempfile
from logging.handlers import RotatingFileHandler

_ROOT = "eth"  # all project loggers live under this namespace
_FORMAT = "%(asctime)s.%(msecs)03d | %(role)-6s | %(levelname)-5s | %(message)s"
_DATEFMT = "%H:%M:%S"
LOG_MAX_BYTES = 5 * 1024 * 1024   # rotate a log file at 5 MB ...
LOG_BACKUPS = 3                   # ... keeping 3 old ones: at most ~20 MB per log name
FALLBACK_DIR_NAME = "EscapeTheHunter"   # %TEMP%\EscapeTheHunter when the wanted log folder fails


class _RoleFilter(logging.Filter):
    """Adds ``record.role`` (the last part of the logger name, e.g. SERVER)."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.role = record.name.rsplit(".", 1)[-1]
        return True


class SafeRotatingFileHandler(RotatingFileHandler):
    """A rotating log that keeps writing if the rotation itself fails (on Windows a second copy of the
    game holding the same file open blocks the rename): it stops rotating for this run instead of
    dropping every later line."""

    def doRollover(self) -> None:
        try:
            super().doRollover()
        except OSError:
            self.maxBytes = 0                 # 0 = never roll over again in this process
            if self.stream is None:
                self.stream = self._open()    # doRollover closed it before the failed rename


def _open_log(path: str) -> logging.Handler:
    """Create the folder and open a rotating log at ``path``. Raises OSError on failure."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)  # "--log-file logs/x.log"
    return SafeRotatingFileHandler(path, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8")


def _file_handler(log_file: str, problems: list[str]) -> logging.Handler | None:
    """The wanted log file, else the same name in the temp folder, else None. Every failure is added to
    ``problems`` so it can be logged once the handlers are set up."""
    fallback = os.path.join(tempfile.gettempdir(), FALLBACK_DIR_NAME, os.path.basename(log_file) or "game.log")
    for path in dict.fromkeys((log_file, fallback)):
        try:
            handler = _open_log(path)
        except OSError as exc:
            problems.append(f"could not open the log file {path}: {exc}")
            continue
        if path != log_file:
            problems.append(f"logging to {path} instead")
        return handler
    return None


def setup_logging(log_file: str | None = None, debug: bool = False) -> None:
    """Configure console (and optional file) output for every project logger. Never raises because of
    the log file (see the module docstring)."""
    root = logging.getLogger(_ROOT)
    for old in root.handlers:
        old.close()
    root.handlers.clear()
    root.setLevel(logging.DEBUG if debug else logging.INFO)
    root.propagate = False
    formatter = logging.Formatter(_FORMAT, datefmt=_DATEFMT)
    handlers: list[logging.Handler] = []
    problems: list[str] = []
    if sys.stdout is not None:   # None in a windowed (--noconsole) .exe: then only the log file
        handlers.append(logging.StreamHandler(sys.stdout))
    if log_file:
        handler = _file_handler(log_file, problems)
        if handler is not None:
            handlers.append(handler)
        elif sys.stdout is None and sys.stderr is not None:
            handlers.append(logging.StreamHandler(sys.stderr))   # last resort: nothing else would show it
    for handler in handlers:
        handler.setFormatter(formatter)
        handler.addFilter(_RoleFilter())
        root.addHandler(handler)
    for problem in problems:   # with no handler at all, Python's last-resort handler prints it to stderr
        get_logger("LOG").warning(problem)


def get_logger(role: str) -> logging.Logger:
    """Logger whose lines are tagged with ``role`` (SERVER, CLIENT, BOT01, ...)."""
    return logging.getLogger(f"{_ROOT}.{role}")
