import pytest
from unittest.mock import MagicMock

from src.core.wallet_watcher_v2 import EnhancedWalletWatcher


def _broken_rpc_factory():
    class _DummyEth:
        @property
        def block_number(self):
            raise ConnectionError("dns resolution failed")

        def contract(self, *args, **kwargs):
            return MagicMock()

    class _DummyW3:
        eth = _DummyEth()

    return _DummyW3()


@pytest.mark.anyio
async def test_wallet_watcher_runs_in_degraded_mode_on_block_sync_failure(monkeypatch):
    def fail_connect_rpc(self):  # noqa: ANN001
        return _broken_rpc_factory()

    monkeypatch.setattr(EnhancedWalletWatcher, "_connect_rpc", fail_connect_rpc)

    watcher = EnhancedWalletWatcher(client=MagicMock())
    assert watcher.enabled is False
    assert watcher.last_checked_block is None
    assert watcher.w3 is not None

    # run() must not raise and should return immediately in degraded mode
    await watcher.run()


@pytest.mark.anyio
async def test_wallet_watcher_runs_in_degraded_mode_when_rpc_connect_fails(monkeypatch):
    def raise_connect_rpc(self):  # noqa: ANN001
        raise ConnectionError("dns resolution failed")

    monkeypatch.setattr(EnhancedWalletWatcher, "_connect_rpc", raise_connect_rpc)

    watcher = EnhancedWalletWatcher(client=MagicMock())
    assert watcher.enabled is False
    assert watcher.last_checked_block is None
    assert watcher.w3 is None

    await watcher.run()
