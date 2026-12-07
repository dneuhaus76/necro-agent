"""Fault log: every error the TUI shows lands here first (append-only text file).

Why: TUI errors are transient - without a log they are gone before the user
can report them. Every 'error'/'info' block that carries an error gets one
line with timestamp, thread and traceback (when available). Unhandled thread
exceptions land here via sys.excepthook / threading.excepthook.

Log path: NECRO_LOG env var, else <dir of NECRO_DB>/necro-fault.log.
"""
import os, sys, threading, time, traceback
from pathlib import Path
from modules.bootstrap.config import db_path


def log_path() -> Path:
    """One config point: NECRO_LOG wins, else next to the DB file."""
    p = os.environ.get("NECRO_LOG")
    if p:
        return Path(p)
    return db_path().parent / "necro-fault.log"


def write(kind: str, text: str) -> None:
    """Append one entry. Never raises: a broken log must not break the app."""
    try:
        p = log_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        exc = traceback.format_exc() if sys.exc_info()[0] else ""
        line = (f"{time.strftime('%Y-%m-%dT%H:%M:%S')} [{threading.current_thread().name}] "
                f"{kind}: {text}")
        if exc:
            line += "\n" + exc.rstrip()
        with open(p, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass  # disk full / permissions: the TUI must keep working


def install_hooks() -> None:
    """Catch exceptions that no try/except covers: main thread + background threads."""
    def _main(kind, value, tb):
        write("unhandled-main", f"{kind.__name__}: {value}")
        sys.__excepthook__(kind, value, tb)

    def _thread(args):
        write("unhandled-thread", f"{args.exc_type.__name__}: {args.exc_value}")

    sys.excepthook = _main
    threading.excepthook = _thread
