"""TaskSupervisor: named daemon threads, exception logging, join_all()."""
import threading
import time

from modules.core import supervisor


def test_submit_runs_fn_and_is_named():
    done = threading.Event()

    def work():
        done.set()

    t = supervisor.submit(work, "unit-test")
    assert done.wait(2)
    assert t.name == "necro:unit-test"
    assert t.daemon  # daemon semantics preserved (exit stays instant)


def test_exception_is_logged_not_raised(monkeypatch, tmp_path):
    monkeypatch.setenv("NECRO_LOG", str(tmp_path / "fault.log"))
    boom = threading.Event()

    def fail():
        try:
            raise ValueError("test failure")
        finally:
            boom.set()

    supervisor.submit(fail, "failing")
    assert boom.wait(2)
    log = tmp_path / "fault.log"
    for _ in range(50):  # the wrapper logs just after fn raises: poll, don't sleep
        if log.exists():
            break
        time.sleep(0.02)
    text = log.read_text()
    assert "failing" in text and "ValueError" in text


def test_join_all_waits_and_reports_alive():
    release = threading.Event()
    supervisor.submit(release.wait, "blocker", 5)
    try:
        assert supervisor.join_all(timeout=0.2) == 1  # still alive after timeout
    finally:
        release.set()
    assert supervisor.join_all(timeout=2) == 0


def test_live_lists_running_tasks():
    release = threading.Event()
    supervisor.submit(release.wait, "live-check", 5)
    try:
        assert "necro:live-check" in supervisor.live()
    finally:
        release.set()
        supervisor.join_all(timeout=2)
    assert "necro:live-check" not in supervisor.live()


def test_kwargs_are_passed_through():
    got = {}
    ev = threading.Event()

    def work(a, b=None):
        got.update(a=a, b=b)
        ev.set()

    supervisor.submit(work, "kwargs", 1, b=2)
    assert ev.wait(2)
    assert got == {"a": 1, "b": 2}