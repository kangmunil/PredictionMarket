import pytest
from types import SimpleNamespace
from unittest.mock import MagicMock

from src.strategies.elite_mimic import EliteMimicAgent


@pytest.mark.anyio
async def test_elite_mimic_degrades_when_watcher_init_fails(monkeypatch):
    async def _fast_status_loop(self):  # noqa: ANN001
        return None

    async def _fast_signal_bridge(self):  # noqa: ANN001
        return None

    monkeypatch.setattr("src.strategies.elite_mimic.WalletWatcher", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("rpc unavailable")))
    monkeypatch.setattr(EliteMimicAgent, "_status_loop", _fast_status_loop)
    monkeypatch.setattr(EliteMimicAgent, "_run_signal_bridge", _fast_signal_bridge)

    agent = EliteMimicAgent(
        client=MagicMock(),
        signal_bus=MagicMock(),
        budget_manager=SimpleNamespace(is_low_capital=False),
        swarm_system=SimpleNamespace(add_trade_record=MagicMock())
    )

    assert agent.wallet_watcher is None
    assert agent._watcher_enabled is False

    # ensure status + signal bridge loop can still execute in degraded mode
    await agent.run()
