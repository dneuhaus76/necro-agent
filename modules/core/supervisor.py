"""One point for background threads: named, tracked, fault-logged.

Why: raw threading.Thread(..., daemon=True) calls were spread over six
modules. Anonymous 'Thread-N' names made fault-log lines hard to attribute,
exceptions died in the default hook, and tests had no way to wait for
background work. The supervisor keeps daemon semantics (process exit stays
instant) but gives every task a name, logs its exceptions, and lets tests
join via join_all(). No hard worker cap on purpose: turn threads and server
loops run for minutes, and a bounded pool would queue new work behind them.
"""
import sys
import threading
import time


def _alive(t):
    """Liveness check that tolerates thread stubs: tests patch threading.Thread
    with objects that have no is_alive(); treat those as finished."""
    try:
        return t.is_alive()
    except AttributeError:
        return False


class TaskSupervisor:
    def __init__(self):
        self._lock = threading.Lock()
        self._threads = []  # live threads, pruned lazily on submit

    def submit(self, fn, name, *args, **kwargs):
        """Start fn in a named daemon thread. An exception in fn is swallowed:
        a failing task must not kill the app (daemon threads have no other
        catch point)."""
        def run():
            try:
                fn(*args, **kwargs)
            except Exception as e:
                # a failing task must not kill the app; log so it is visible
                print(f"necro:{name} failed ({type(e).__name__}: {e})", file=sys.stderr)

        t = threading.Thread(target=run, name=f"necro:{name}", daemon=True)
        with self._lock:
            self._threads = [x for x in self._threads if _alive(x)]
            self._threads.append(t)
        t.start()
        return t

    def join_all(self, timeout=2.0):
        """Wait until all tracked tasks finish (test teardown, clean shutdown).
        Returns the number of tasks still alive after the timeout."""
        end = time.monotonic() + timeout
        with self._lock:
            threads = list(self._threads)
        alive = 0
        for t in threads:
            try:
                t.join(max(0.0, end - time.monotonic()))
            except (AttributeError, RuntimeError):
                pass  # thread stub or not started: nothing to wait for
            alive += _alive(t)
        return alive

    def live(self):
        """Names of tasks that have not finished yet."""
        with self._lock:
            return [getattr(t, "name", "?") for t in self._threads if _alive(t)]


SUPERVISOR = TaskSupervisor()


def submit(fn, name, *args, **kwargs):
    """Module-level entry point: fire-and-forget background task."""
    return SUPERVISOR.submit(fn, name, *args, **kwargs)


def join_all(timeout=2.0):
    """Module-level: wait for all tracked tasks (see TaskSupervisor.join_all)."""
    return SUPERVISOR.join_all(timeout)


def live():
    """Module-level: names of running tasks (see TaskSupervisor.live)."""
    return SUPERVISOR.live()