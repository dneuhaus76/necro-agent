"""Tests for modules/core/inference.sse_events – SSE stream parser."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "modules"))

from core.inference import sse_events


def _stream(*lines):
    """A fake response object: iterable of bytes lines."""
    return list(lines)


def test_parses_valid_data_lines():
    resp = _stream(
        b'data: {"choices":[{"delta":{"content":"hi"}}]}',
        b'data: {"choices":[{"delta":{"content":"!"}}]}',
        b'data: [DONE]',
    )
    out = list(sse_events(resp))
    assert len(out) == 2
    assert out[0]["choices"][0]["delta"]["content"] == "hi"
    assert out[1]["choices"][0]["delta"]["content"] == "!"


def test_skips_done():
    resp = _stream(b'data: [DONE]')
    assert list(sse_events(resp)) == []


def test_skips_non_data_lines():
    """Comment lines (keep-alive) and empty lines are skipped."""
    resp = _stream(
        b": keep-alive",
        b"",
        b"event: message",
        b'data: {"ok": true}',
    )
    out = list(sse_events(resp))
    assert out == [{"ok": True}]


def test_skips_malformed_json():
    """A data line with broken JSON is skipped, not raised."""
    resp = _stream(
        b'data: {broken json',
        b'data: {"valid": 1}',
    )
    out = list(sse_events(resp))
    assert out == [{"valid": 1}]


def test_strips_whitespace():
    """Leading/trailing whitespace on data lines is handled."""
    resp = _stream(
        b'  data: {"a": 1}  ',
        b'\tdata:{"b":2}\n',
    )
    out = list(sse_events(resp))
    assert out == [{"a": 1}, {"b": 2}]


def test_empty_stream():
    assert list(sse_events(_stream())) == []
