"""llama.cpp publishes BOTH context_length (model max) and --ctx-size in
status.args (configured runtime window). The configured value must win - it is
what the server actually uses. Without this fix, a model with a 262k max window
but a 65k --ctx-size would report 262k and the agent would plan for a window
the server does not have.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from modules.core import probe

MODEL = "Ornith1.5-35B"

# llama.cpp model object: context_length (model max) + status.args (--ctx-size)
LLAMACPP = {
    "id": MODEL,
    "context_length": 262144,  # model max - must be IGNORED
    "status": {"value": "loaded", "args": [
        "--ctx-size", "65536",  # configured runtime window - must WIN
        "--model", "/opt/models/Ornith-1.5-35B-A3B-MTP.i1-Q4_K_M.gguf",
        "--threads", "16",
        "--temperature", "0.3",
        "--top-k", "20",
        "--top-p", "0.95",
        "--flash-attn", "true",
        "--n-gpu-layers", "all",
    ]},
    "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
    "created": 1795193589,
}

# Hosted API model object: context_length only, no status.args
HOSTED = {
    "id": "deepseek-chat",
    "context_length": 64000,
    "name": "DeepSeek Chat",
    "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
}


class _Server(BaseHTTPRequestHandler):
    """Routes: /v1/models -> list answer; /v1/models/<id> -> 404 (llama.cpp has no single route)."""
    def do_GET(self):  # noqa: N802
        if self.path == "/v1/models":
            body = json.dumps({"data": [LLAMACPP, HOSTED]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *a):
        pass


@pytest.fixture
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Server)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/v1"
    srv.shutdown()
    srv.server_close()


def test_llamacpp_ctx_size_wins_over_context_length(server):
    """The configured --ctx-size (65536) must beat the model max context_length (262144)."""
    info = probe.fetch_model_info(server, MODEL, 8192)
    assert info["ctx"] == 65536, f"--ctx-size must win: got {info['ctx']}, expected 65536"
    assert info["status"] == "loaded"
    assert info["arch"] == "text->text"
    assert info["file"] == "Ornith-1.5-35B-A3B-MTP.i1-Q4_K_M.gguf"
    assert info["threads"] == "16"
    assert info["temp"] == "0.3"
    assert info["top_k"] == "20"
    assert info["top_p"] == "0.95"
    assert info["flash_attn"] == "true"
    assert info["gpu_layers"] == "all"


def test_hosted_api_still_uses_context_length(server):
    """A hosted API (no status.args) must still read context_length."""
    info = probe.fetch_model_info(server, "deepseek-chat", 8192)
    assert info["ctx"] == 64000, f"hosted context_length must work: got {info['ctx']}"
    assert info["status"] == "DeepSeek Chat"


def test_llamacpp_details_direct():
    """Unit test for _llamacpp_details: the configured value wins."""
    info = probe.default_info(8192)
    args = LLAMACPP["status"]["args"]
    probe._llamacpp_details(info, LLAMACPP, args)
    assert info["ctx"] == 65536
    assert info["file"] == "Ornith-1.5-35B-A3B-MTP.i1-Q4_K_M.gguf"
    assert info["threads"] == "16"


def test_llamacpp_no_ctx_size_falls_back():
    """When --ctx-size is absent from args, the fallback ctx is kept."""
    m = {
        "id": "NoCtx",
        "context_length": 100000,
        "status": {"value": "loaded", "args": ["--model", "/opt/models/x.gguf"]},
        "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
    }
    info = probe.default_info(8192)
    probe._llamacpp_details(info, m, m["status"]["args"])
    assert info["ctx"] == 8192  # fallback, no --ctx-size to override
