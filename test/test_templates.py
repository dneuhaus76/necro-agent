"""Tests for modules/core/templates.py – expand() function."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "modules"))

from core.templates import TEMPLATES, expand


def test_expand_known_cmd_with_rest():
    r = expand("/review", "modules/tools.py")
    assert r is not None
    assert r.endswith("Focus: modules/tools.py")
    assert "Review the following code" in r


def test_expand_known_cmd_no_rest():
    r = expand("/review")
    assert r is not None
    assert r == TEMPLATES["/review"].strip()
    # no trailing whitespace
    assert r == r.rstrip()


def test_expand_empty_string_rest():
    """rest='' should behave the same as rest omitted."""
    a = expand("/test")
    b = expand("/test", "")
    assert a == b
    assert a == a.rstrip()


def test_expand_unknown_cmd():
    assert expand("/unknown") is None
    assert expand("/unknown", "text") is None


def test_expand_all_templates_no_trailing_space():
    for cmd in TEMPLATES:
        r = expand(cmd)
        assert r == r.rstrip(), f"{cmd} has trailing whitespace"
