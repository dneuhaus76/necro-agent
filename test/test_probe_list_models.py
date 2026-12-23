"""The /model picker lists the server's models from GET /models.

A provider without a /models endpoint (Google, BigMoe) or a dead server must
yield an empty list - never raise - so the picker falls back to manual entry.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from modules.core import probe


class _Server(BaseHTTPRequestHandler):
    routes = {}

    def do_GET(self):
        route = type(self).routes.get(self.path)
        if route is None:
            self.send_response(404)
            self.end_headers()
            return
        body = json.dumps(route).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):  # keep the test output clean
        pass


@pytest.fixture
def server():
    def make(routes):
        _Server.routes = routes
        srv = ThreadingHTTPServer(("127.0.0.1", 0), _Server)
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        return srv, f"http://127.0.0.1:{srv.server_address[1]}/v1"
    made = []
    def factory(routes):
        srv, base = make(routes)
        made.append(srv)
        return base
    yield factory
    for srv in made:
        srv.shutdown()
        srv.server_close()


def test_ids_are_returned_sorted(server):
    """The picker wants a stable order: ids come back sorted, not in server order."""
    base = server({"/v1/models": {"data": [
        {"id": "zeta"}, {"id": "alpha"}, {"id": "mid"}]}})
    assert probe.list_models(base) == ["alpha", "mid", "zeta"]


def test_entries_without_an_id_are_skipped(server):
    """A malformed entry (no 'id') must not crash the picker."""
    base = server({"/v1/models": {"data": [{"id": "a"}, {}, {"name": "no-id"}, 42]}})
    assert probe.list_models(base) == ["a"]


def test_missing_endpoint_yields_empty(server):
    """A provider without /models (Google, BigMoe): empty list, no exception."""
    base = server({})  # every path -> 404
    assert probe.list_models(base) == []


def test_dead_server_yields_empty():
    """A closed port must not raise - the picker falls back to manual entry."""
    assert probe.list_models("http://127.0.0.1:1/v1", timeout=1) == []
