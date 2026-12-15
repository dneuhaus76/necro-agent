"""PEERING is its own start parameter (env NECRO_PEER_API / cfg 'peer_api')
that activates the Peer-API/peer tool on top of the main switch."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def test_peering_flag_resolution(monkeypatch):
    """_flag: env wins over cfg, both win over the default (off)."""
    import necro
    monkeypatch.delenv("NECRO_PEER_API", raising=False)
    monkeypatch.setitem(necro.CFG, "peer_api", True)
    assert necro._flag("NECRO_PEER_API", "peer_api", False) is True
    monkeypatch.setenv("NECRO_PEER_API", "0")  # env off beats cfg on
    assert necro._flag("NECRO_PEER_API", "peer_api", False) is False
    monkeypatch.delenv("NECRO_PEER_API")
    monkeypatch.delitem(necro.CFG, "peer_api")
    assert necro._flag("NECRO_PEER_API", "peer_api", False) is False

