"""GlobalRiskManager daily-basis and strategy cooldown tests."""

from datetime import datetime, timedelta

import pytest

from src.core.global_risk_manager import GlobalRiskManager


class DummyPnlTracker:
    def __init__(self, total_pnl: float = 0.0):
        self._total_pnl = total_pnl
        self.active_trades = {}

    def get_summary(self):
        return {"total_pnl": self._total_pnl}


def _make_manager(total_pnl: float, equity: float = 1000.0):
    manager = GlobalRiskManager()
    manager.set_dependencies(DummyPnlTracker(total_pnl), None, None)
    manager.start_of_day_equity = equity
    return manager


@pytest.mark.anyio
async def test_lifetime_loss_does_not_trip_daily_breaker():
    manager = _make_manager(total_pnl=-30.0)
    # Simulate a day rollover: previous cumulative loss belongs to yesterday.
    manager.last_reset_date = datetime.now().date() - timedelta(days=1)

    is_safe = await manager.check_global_safety()

    assert is_safe is True
    assert manager.circuit_breaker_active is False
    assert manager.start_of_day_equity == pytest.approx(970.0)
    assert manager.day_start_realized_pnl == pytest.approx(-30.0)


@pytest.mark.anyio
async def test_daily_loss_trips_breaker():
    manager = _make_manager(total_pnl=-25.0)

    is_safe = await manager.check_global_safety()

    assert is_safe is False
    assert manager.circuit_breaker_active is True


@pytest.mark.anyio
async def test_breaker_auto_resets_on_new_day():
    manager = _make_manager(total_pnl=-25.0)
    assert await manager.check_global_safety() is False

    # Next calendar day: loss is carried into the baseline, breaker resets.
    manager.last_reset_date = datetime.now().date() - timedelta(days=1)
    is_safe = await manager.check_global_safety()

    assert is_safe is True
    assert manager.circuit_breaker_active is False


@pytest.mark.anyio
async def test_strategy_cooldown_on_single_trade_loss():
    manager = GlobalRiskManager()

    # -4.9% stays above the default -5% threshold.
    manager.register_trade_outcome("statarb", -0.49, -4.9)
    assert manager.can_trade_strategy("statarb") is True

    manager.register_trade_outcome("statarb", -0.51, -5.1)
    assert manager.can_trade_strategy("statarb") is False


@pytest.mark.anyio
async def test_strategy_cooldown_expires():
    manager = GlobalRiskManager()
    manager.strategy_cooldowns["news_scalper"] = datetime.now() - timedelta(seconds=1)

    assert manager.can_trade_strategy("news_scalper") is True
