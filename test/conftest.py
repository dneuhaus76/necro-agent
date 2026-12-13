"""Test isolation: no test may leave a running background service behind.

Two leaks made the suite slower with every run and finally blocked the whole
container: (1) every PeerAPI object started an accept loop plus a worker thread
and nothing stopped them - ~39 objects piled up ~78 idle threads; (2) every
TelegramBot started a long-poll loop that talked to the REAL api.telegram.org
(invalid token, no route -> SSL retry every 3 s). Measured CPU-bound work at the
end of a full run was 9x slower than in a clean process, so the suite "hung"
even after the last test.
"""

import pytest

# saved by no_telegram_poll: the real TelegramBot._loop (tests must not start it)
ORIG_TG_LOOP = None


@pytest.fixture(autouse=True)
def isolated_peer_dir(tmp_path_factory, monkeypatch):
    """A private discovery dir for the whole suite. Without it, api.PEER_DIR
    points at /tmp/necro - the LIVE directory of running instances - and every
    scan sees real sibling files (flaky peer-list tests). Session scope keeps
    the dir OUT of per-test tmp_path dirs: tests that inspect their own
    tmp_path (e.g. 'no leftover tmp files') must not see it."""
    from modules.io import api
    d = tmp_path_factory.mktemp("peerdir")
    old = api.PEER_DIR
    api.PEER_DIR = d
    yield d
    api.PEER_DIR = old


@pytest.fixture(autouse=True)
def reset_peer_cfg_cache(monkeypatch):
    """The resolve-once cache in api.py is filled by the first test that reads
    peer config. Later tests set env overrides (e.g. NECRO_PEER_TURN_TIMEOUT_S=77)
    but would read the stale value. Reset the guard before each test so every
    test resolves from its own environment; production keeps resolve-once."""
    from modules.io import api
    monkeypatch.setattr(api, "_RESOLVED", False)
    monkeypatch.setattr(api, "_CFG_INJECTED", False)
    monkeypatch.setattr(api, "_PEER_TIMEOUT_CACHED", None)


@pytest.fixture(autouse=True)
def close_peer_apis():
    """Close every PeerAPI a test built and did not close itself."""
    yield
    from modules.io import api
    api.close_all()


@pytest.fixture(autouse=True)
def close_session_dbs(monkeypatch):
    """Close every SessionDB a test built (via necro.App() or directly) and did
    not close itself. Without this, 13 tests leak sqlite connections that GC
    finalizes during the NEXT test - pytest attributes the ResourceWarning to
    the wrong test (flaky strict-mode failures)."""
    from modules.core.sessiondb import SessionDB
    created = []
    orig_init = SessionDB.__init__

    def tracking_init(self, path):
        orig_init(self, path)
        created.append(self)

    monkeypatch.setattr(SessionDB, "__init__", tracking_init)
    yield
    for db in created:
        if not db.closed:
            db.close()


@pytest.fixture(autouse=True)
def no_telegram_poll(monkeypatch):
    """TelegramBot starts a long-poll thread in __init__. A test must not reach
    the real Bot API - it would fight with the live NECRO bot for the updates
    (Telegram answers 409 to the second poller). Only the poll loop is disabled;
    _route() and send() stay testable."""
    from modules.io import tg
    # the real loop is saved once (import-time value) so a test can drive it
    # explicitly without starting a background poller
    global ORIG_TG_LOOP
    if ORIG_TG_LOOP is None:
        ORIG_TG_LOOP = tg.TelegramBot._loop
    monkeypatch.setattr(tg.TelegramBot, "_loop", lambda self: None)
