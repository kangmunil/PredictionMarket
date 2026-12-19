import pytest

from decimal import Decimal

from src.core.health_monitor import HealthMonitor, record_error, record_heartbeat, record_trade


@pytest.mark.anyio
async def test_health_monitor_collect_metrics_no_redis_is_degraded_and_non_crashing():
    monitor = HealthMonitor(redis=None, budget_manager=None, rate_limiter=None)

    metrics = await monitor.collect_metrics()

    assert metrics.redis_connected is False
    assert metrics.active_bots == []
    assert metrics.crashed_bots == []
    assert metrics.total_capital == Decimal("0")
    assert metrics.allocated_capital == Decimal("0")
    assert metrics.available_capital == Decimal("0")
    assert metrics.utilization_pct == 0.0


@pytest.mark.anyio
async def test_health_monitor_redis_optional_helpers_are_noop():
    # These helpers should be safe to call without redis
    await record_heartbeat(None, "HealthMonitor")
    await record_error(None, "system", "cache unavailable")
    await record_trade(None, True, Decimal("1.23"), strategy="test")


@pytest.mark.anyio
async def test_health_monitor_save_metrics_with_no_redis_noop():
    monitor = HealthMonitor(redis=None, budget_manager=None, rate_limiter=None)

    metrics = await monitor.collect_metrics()
    # Should not raise
    await monitor.save_metrics_to_redis(metrics)
