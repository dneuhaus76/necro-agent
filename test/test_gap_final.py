"""Gap closure: probe.has_details.
All other remaining gaps are nested closures (not importable, exercised indirectly)."""

from modules.core import probe

# ---- probe.has_details ----

def test_has_details_none_info():
    """No info at all -> False."""
    assert probe.has_details(None, 4096) is False

def test_has_details_with_arch():
    """arch is set -> True (real details published)."""
    assert probe.has_details({"arch": "llama", "ctx": 4096}, 4096) is True

def test_has_details_ctx_differs():
    """ctx differs from the fallback -> True (server published a real value)."""
    assert probe.has_details({"arch": "", "ctx": 8192}, 4096) is True

def test_has_details_only_fallback():
    """No arch, ctx equals the fallback -> False (only the default was filled in)."""
    assert probe.has_details({"arch": "", "ctx": 4096}, 4096) is False
