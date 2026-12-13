"""peer_status_loop - first check after 3 s, then 30 s loop; the Peer-API
line is green (ACCENT) while a peer is online, neutral (MUTED) otherwise."""
import os
import threading

import pytest


class FakeApp:
    def __init__(self, blk=None):
        self.lock = threading.RLock()
        self.dirty = False
        self.peer_blk = blk


class FakeBlk:
    def __init__(self):
        self.color = None


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Isolated peer discovery dir + import necro (no side effects beyond cfg read)."""
    peer_dir = tmp_path / "peers"
    peer_dir.mkdir()
    monkeypatch.setenv("NECRO_PEER_DIR", str(peer_dir))
    monkeypatch.setenv("NECRO_DB", str(tmp_path / "necro.db"))
    import necro
    return necro, peer_dir


def _run_first_check(necro, app, blk, monkeypatch, instances):
    """Run peer_status_loop until the first check finished; returns the sleep calls."""
    from modules.io import api
    monkeypatch.setattr(api, "peer_instances", lambda: instances)
    monkeypatch.setattr(api, "OWN_ID", "self")
    sleeps = []

    class StopLoop(Exception):
        pass

    def fake_sleep(s):
        sleeps.append(s)
        if len(sleeps) >= 61:  # startup delay + first loop delay -> stop here
            raise StopLoop
    monkeypatch.setattr(necro.time, "sleep", fake_sleep)

    def target():
        try:
            necro.peer_status_loop(app)
        except StopLoop:
            pass
    t = threading.Thread(target=target, daemon=True)
    t.start()
    t.join(10)
    assert not t.is_alive()
    return sleeps


def test_first_check_after_3s_then_30s(env, monkeypatch):
    necro, peer_dir = env
    blk = FakeBlk()
    app = FakeApp(blk)
    sleeps = _run_first_check(necro, app, blk, monkeypatch, [])
    assert sleeps[0] == 3    # first check after 3 s (was 30 s)
    assert sleeps[1] == 0.5  # loop delay is sliced for fast stop reaction
    assert sum(s for s in sleeps[1:]) >= 29  # slices add up to ~30 s


def test_online_peer_turns_line_green(env, monkeypatch):
    necro, peer_dir = env
    blk = FakeBlk()
    app = FakeApp(blk)
    inst = [{"id": "peer1", "pid": os.getpid(), "cwd": "/tmp", "port": 1, "token": "t"}]
    _run_first_check(necro, app, blk, monkeypatch, inst)
    assert blk.color == necro.ACCENT
    assert app.dirty is True


def test_no_peer_stays_dark(env, monkeypatch):
    necro, peer_dir = env
    blk = FakeBlk()
    app = FakeApp(blk)
    _run_first_check(necro, app, blk, monkeypatch, [])
    assert blk.color == necro.MUTED
    assert app.dirty is True


def test_own_instance_not_counted(env, monkeypatch):
    """OWN_ID is excluded - a running instance must not light up its own line."""
    necro, peer_dir = env
    blk = FakeBlk()
    app = FakeApp(blk)
    inst = [{"id": "self", "pid": os.getpid(), "cwd": "/tmp", "port": 1, "token": "t"}]
    _run_first_check(necro, app, blk, monkeypatch, inst)
    assert blk.color == necro.MUTED


def test_new_session_replaces_block(env, monkeypatch):
    """/clear//new replaces the Peer-API block while the SAME loop runs - it must
    color the NEW block, not the discarded old one (regression: line stayed
    MUTED after /new). The peer stays online, so no state change triggers it."""
    necro, peer_dir = env
    old_blk = FakeBlk()
    app = FakeApp(old_blk)
    inst = [{"id": "peer1", "pid": os.getpid(), "cwd": "/tmp", "port": 1, "token": "t"}]
    from modules.io import api
    monkeypatch.setattr(api, "peer_instances", lambda: inst)
    monkeypatch.setattr(api, "OWN_ID", "self")
    sleeps = []
    new_blk = FakeBlk()

    class StopLoop(Exception):
        pass

    def fake_sleep(s):
        sleeps.append(s)
        if len(sleeps) == 2:  # /new happens between check 1 and check 2
            app.peer_blk = new_blk
        if len(sleeps) >= 62:  # after the first full 30 s delay (60 slices)
            raise StopLoop
    monkeypatch.setattr(necro.time, "sleep", fake_sleep)

    def target():
        try:
            necro.peer_status_loop(app)
        except StopLoop:
            pass
    t = threading.Thread(target=target, daemon=True)
    t.start()
    t.join(10)
    assert not t.is_alive()
    assert old_blk.color == necro.ACCENT     # colored before /new
    assert new_blk.color == necro.ACCENT     # recolored after /new (same state)


def test_turn_abort_does_not_kill_loop(env, monkeypatch):
    """app.stop is the per-turn abort flag (Esc/^c sets it, turn start clears it) -
    the status loop must survive a set/clear cycle and still color blocks after /new.
    Regression: the old code read app.stop as shutdown signal, so one mid-turn abort
    killed the 30 s loop for good; the Peer-API line then stayed MUTED forever."""
    necro, peer_dir = env
    blk1 = FakeBlk()
    app = FakeApp(blk1)
    app.stop = threading.Event()   # real App carries this flag; toggle it mid-run
    inst = [{"id": "peer1", "pid": os.getpid(), "cwd": "/tmp", "port": 1, "token": "t"}]
    from modules.io import api
    monkeypatch.setattr(api, "peer_instances", lambda: inst)
    monkeypatch.setattr(api, "OWN_ID", "self")
    sleeps = []
    blk2 = FakeBlk()

    class StopLoop(Exception):
        pass

    def fake_sleep(s):
        sleeps.append(s)
        if len(sleeps) == 10:   # mid-window abort (Esc/^c during a turn)
            app.stop.set()
        elif len(sleeps) == 40:  # next turn starts, flag cleared again
            app.stop.clear()
        elif len(sleeps) == 50:  # /new between checks: fresh block to color
            app.peer_blk = blk2
        if len(sleeps) >= 63:   # after check 1 + full 30 s window + check 2
            raise StopLoop
    monkeypatch.setattr(necro.time, "sleep", fake_sleep)

    def target():
        try:
            necro.peer_status_loop(app)
        except StopLoop:
            pass
    t = threading.Thread(target=target, daemon=True)
    t.start()
    t.join(10)
    assert not t.is_alive()
    assert blk2.color == necro.ACCENT  # loop survived the abort and colored /new's block


def test_quit_stops_loop(env, monkeypatch):
    """app.quit (real shutdown) ends the loop - no polling after exit."""
    necro, peer_dir = env
    blk = FakeBlk()
    app = FakeApp(blk)
    app.quit = False  # real App carries this flag; set it mid-run
    calls = []

    def fake_sleep(_s):
        calls.append(1)
        if len(calls) == 5:   # during the first window: quit (real shutdown)
            app.quit = True
        assert len(calls) <= 200, "loop did not stop on quit"
    monkeypatch.setattr(necro.time, "sleep", fake_sleep)

    errs = []

    def target():
        try:
            necro.peer_status_loop(app)
        except BaseException as e:  # the assert above surfaces here if ignored
            errs.append(e)
    t = threading.Thread(target=target, daemon=True)
    t.start()
    t.join(10)
    assert not t.is_alive() and not errs
