import asyncio
from types import SimpleNamespace

from core.playwright_manager import PlaywrightMCPManager


def test_manager_is_alive_false_without_process():
    mgr = PlaywrightMCPManager(shared_cdp=True)
    mgr.cdp_url = "http://127.0.0.1:1"
    assert mgr.is_alive() is False


def test_manager_is_alive_false_when_process_exited():
    mgr = PlaywrightMCPManager(shared_cdp=True)
    mgr.cdp_url = "http://127.0.0.1:1"
    mgr._chrome_process = SimpleNamespace(returncode=1)
    assert mgr.is_alive() is False


def test_manager_is_alive_true_when_port_open(monkeypatch):
    mgr = PlaywrightMCPManager(shared_cdp=True)
    mgr.cdp_url = "http://127.0.0.1:65000"
    mgr._chrome_process = SimpleNamespace(returncode=None)

    class _Sock:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr("socket.create_connection", lambda *a, **k: _Sock())
    assert mgr.is_alive() is True
