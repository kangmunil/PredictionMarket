import pytest
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from run_swarm import SwarmSystem


@pytest.mark.anyio
async def test_swarm_shutdown_is_idempotent_with_mock_agents():
    system = SwarmSystem()
    system.running = True
    system.tasks = []

    # Provide no-op async close/shutdown hooks for closeable dependencies.
    system.news_agent = AsyncMock(shutdown=AsyncMock())
    system.stat_arb_agent = AsyncMock(shutdown=AsyncMock())
    system.mimic_agent = AsyncMock(shutdown=AsyncMock())
    system.arb_agent = AsyncMock(shutdown=AsyncMock())
    system.trend_agent = AsyncMock(shutdown=AsyncMock())
    system.liquidity_sniper = AsyncMock(shutdown=AsyncMock())
    system.spread_scalper = AsyncMock(shutdown=AsyncMock())
    system.health_monitor = AsyncMock(shutdown=AsyncMock())
    system.bus = AsyncMock()
    system.client = AsyncMock(shutdown=AsyncMock(), close=AsyncMock())
    system.gamma_client = AsyncMock(shutdown=AsyncMock(), close=AsyncMock())
    system.redis = AsyncMock(aclose=AsyncMock())

    # A one-off task to ensure cancellation + gather path is exercised.
    async def hanging_task():
        try:
            while True:
                await asyncio.sleep(1000)
        except asyncio.CancelledError:
            return

    task = asyncio.create_task(hanging_task(), name="test-hang")
    system.tasks.append(task)
    system.notifier_task = None

    await system.shutdown()
    await system.shutdown()  # idempotent second call should return silently

    assert task.cancelled() or task.done()
    system.news_agent.shutdown.assert_awaited_once()
    system.stat_arb_agent.shutdown.assert_awaited_once()
    system.trend_agent.shutdown.assert_awaited_once()
    assert system.client.shutdown.await_count == 1
    assert system.gamma_client.shutdown.await_count == 1


@pytest.mark.anyio
async def test_run_swarm_skips_mimic_when_not_configured(monkeypatch):
    system = SwarmSystem()

    called = []

    def fake_component(name):
        return SimpleNamespace(
            run=AsyncMock(side_effect=lambda *args, **kwargs: called.append(name)),
            shutdown=AsyncMock(),
        )

    async def fake_setup(dry_run: bool = False):
        system.news_agent = fake_component("news")
        system.stat_arb_agent = fake_component("stat")
        system.mimic_agent = None
        system.arb_agent = fake_component("arb")
        system.trend_agent = fake_component("trend")
        system.liquidity_sniper = fake_component("sniper")
        system.spread_scalper = fake_component("spread")
        system.health_monitor = fake_component("health")
        system.market_ranker = SimpleNamespace(
            run_periodic_ranking=AsyncMock(side_effect=lambda: called.append("market_ranker")),
            shutdown=AsyncMock(),
        )
        system.client = SimpleNamespace(
            start_ws=AsyncMock(),
            shutdown=AsyncMock(),
            close=AsyncMock(),
        )
        system.gamma_client = SimpleNamespace(
            shutdown=AsyncMock(),
            close=AsyncMock(),
        )
        system.bus = AsyncMock()
        system._daily_report_task = AsyncMock(side_effect=lambda: called.append("daily"))
        system._status_watchdog_task = AsyncMock(side_effect=lambda: called.append("watchdog"))
        system._swarm_heartbeat_task = AsyncMock(side_effect=lambda: called.append("heartbeat"))
        system._dashboard_ticker_task = AsyncMock(side_effect=lambda: called.append("dashboard"))
        system._dashboard_api_task = AsyncMock(side_effect=lambda: called.append("dashboard_api"))
        system._global_risk_monitor = AsyncMock(side_effect=lambda: called.append("risk"))
        system._reevaluation_watchdog_task = AsyncMock(side_effect=lambda: called.append("reeval"))

    monkeypatch.setenv("ENABLE_WEBSOCKET", "false")
    system.setup = fake_setup
    system._hydrate_positions = AsyncMock()

    await system.run(dry_run=True)

    assert system.mimic_agent is None
    assert "mimic" not in called
    system.news_agent.shutdown.assert_awaited_once()
    system.stat_arb_agent.shutdown.assert_awaited_once()
    system.arb_agent.shutdown.assert_awaited_once()


@pytest.mark.anyio
async def test_run_swarm_skips_poly_ws_when_disabled(monkeypatch):
    system = SwarmSystem()

    called: list[str] = []

    def fake_component(name):
        return SimpleNamespace(
            run=AsyncMock(side_effect=lambda *args, **kwargs: called.append(name)),
            run_periodic_ranking=AsyncMock(side_effect=lambda: called.append(f"{name}_ranker")
            ),
            shutdown=AsyncMock(),
        )

    async def fake_setup(dry_run: bool = False):
        system.news_agent = fake_component("news")
        system.stat_arb_agent = fake_component("stat")
        system.mimic_agent = fake_component("mimic")
        system.arb_agent = fake_component("arb")
        system.trend_agent = fake_component("trend")
        system.liquidity_sniper = fake_component("sniper")
        system.spread_scalper = fake_component("spread")
        system.health_monitor = fake_component("health")
        system.market_ranker = SimpleNamespace(
            run_periodic_ranking=AsyncMock(side_effect=lambda: called.append("market_ranker")),
            shutdown=AsyncMock(),
        )
        system.client = SimpleNamespace(
            start_ws=AsyncMock(side_effect=lambda: called.append("poly_ws")),
            shutdown=AsyncMock(),
            close=AsyncMock(),
        )
        system.gamma_client = SimpleNamespace(
            shutdown=AsyncMock(),
            close=AsyncMock(),
        )
        system.bus = AsyncMock()
        system._daily_report_task = AsyncMock(side_effect=lambda: called.append("daily"))
        system._status_watchdog_task = AsyncMock(side_effect=lambda: called.append("watchdog"))
        system._swarm_heartbeat_task = AsyncMock(side_effect=lambda: called.append("heartbeat"))
        system._dashboard_ticker_task = AsyncMock(side_effect=lambda: called.append("dashboard"))
        system._dashboard_api_task = AsyncMock(side_effect=lambda: called.append("dashboard_api"))
        system._global_risk_monitor = AsyncMock(side_effect=lambda: called.append("risk"))
        system._reevaluation_watchdog_task = AsyncMock(side_effect=lambda: called.append("reeval"))

    monkeypatch.setenv("ENABLE_WEBSOCKET", "false")
    system.setup = fake_setup
    system._hydrate_positions = AsyncMock()

    await system.run(dry_run=True)

    # start_ws should never be scheduled when websocket is disabled.
    assert called.count("poly_ws") == 0
    assert "news" in called
