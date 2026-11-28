"""Tests for modules/io/tools.atomic_write – crash-safe file write."""
import sys, os, stat
from pathlib import Path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "modules"))

from modules.io.tools import atomic_write


def test_basic_write(tmp_path):
    p = tmp_path / "out.txt"
    atomic_write(p, "hello")
    assert p.read_text() == "hello"
    # no leftover temp file
    assert list(tmp_path.glob("*.tmp")) == []


def test_overwrites_existing(tmp_path):
    p = tmp_path / "out.txt"
    p.write_text("old")
    atomic_write(p, "new")
    assert p.read_text() == "new"


def test_preserves_mode_of_existing_target(tmp_path):
    """A target with u+x (0o755) keeps its mode after rewrite."""
    p = tmp_path / "script.sh"
    p.write_text("#!/bin/sh\n")
    os.chmod(p, 0o755)
    atomic_write(p, "#!/bin/sh\nnew line\n")
    assert stat.S_IMODE(p.stat().st_mode) == 0o755


def test_explicit_mode_overrides(tmp_path):
    """mode=0o600 sets the target to that permission (e.g. a secret file)."""
    p = tmp_path / "secret.txt"
    atomic_write(p, "top secret", mode=0o600)
    assert stat.S_IMODE(p.stat().st_mode) == 0o600


def test_no_temp_leftover_on_success(tmp_path):
    p = tmp_path / "out.txt"
    atomic_write(p, "data")
    leftovers = [f for f in tmp_path.iterdir() if f.suffix == ".tmp"]
    assert leftovers == []


def test_cleanup_on_oserror(tmp_path, monkeypatch):
    """A failure during replace must remove the temp file and re-raise."""
    p = tmp_path / "out.txt"

    real_replace = os.replace
    def boom(src, dst):
        raise OSError("disk full")
    monkeypatch.setattr(os, "replace", boom)
    try:
        atomic_write(p, "data")
        assert False, "expected OSError"
    except OSError as e:
        assert "disk full" in str(e)
    # temp file cleaned up, target not created
    assert list(tmp_path.glob("*.tmp")) == []
    assert not p.exists()


def test_creates_content_with_unicode(tmp_path):
    p = tmp_path / "uni.txt"
    atomic_write(p, "\u00e9\u4e2d\U0001f600")  # é中😀
    assert p.read_text() == "\u00e9\u4e2d\U0001f600"
