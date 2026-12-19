import asyncio
from datetime import datetime

import pytest

from src.core.signal_bus import (
    SignalBus,
    Signal,
    SignalType,
    SignalPriority,
)


@pytest.mark.anyio
async def test_signal_bus_singleton_and_get_instance():
    bus1 = SignalBus()
    bus2 = SignalBus()
    bus3 = await SignalBus.get_instance()

    assert bus1 is bus2
    assert bus2 is bus3


@pytest.mark.anyio
async def test_signal_publish_subscribe_callback_delivery():
    bus = SignalBus()
    received = []

    async def callback(signal: Signal):
        received.append(signal.data.get("headline"))

    bus.subscribe(SignalType.NEWS_EVENT, "test_bot", callback)

    await bus.publish(
        Signal(
            signal_type=SignalType.NEWS_EVENT,
            priority=SignalPriority.HIGH,
            source_bot="tester",
            timestamp=datetime.now(),
            ttl=30,
            data={"headline": "ETF approved", "sentiment_score": 0.85},
        )
    )

    assert received == ["ETF approved"]


@pytest.mark.anyio
async def test_update_signal_and_snapshot():
    bus = SignalBus()
    await bus.update_signal("token_a", "NEWS", score=0.75, label="positive")
    await bus.update_signal("token_a", "WHALE", score=0.6, side="BUY")

    snap = await bus.get_signal_snapshot()
    assert "token_a" in snap
    assert snap["token_a"]["sentiment_score"] == 0.75
    assert snap["token_a"]["whale_activity_score"] == 0.6


@pytest.mark.anyio
async def test_hot_token_filtering_works():
    bus = SignalBus()
    await bus.update_signal("cold", "NEWS", score=0.1)
    await bus.update_signal("hot", "NEWS", score=0.8)

    hot = await bus.get_hot_tokens(min_sentiment=0.6)
    assert "hot" in hot
    assert "cold" not in hot


@pytest.mark.anyio
async def test_signal_propagation_latency_p95_under_200ms():
    bus = SignalBus()
    latencies_ms = []

    async def callback(signal: Signal):
        sent = signal.data["sent_ts"]
        now = asyncio.get_running_loop().time()
        latencies_ms.append((now - sent) * 1000.0)

    bus.subscribe(SignalType.MARKET_OPPORTUNITY, "latency_probe", callback)

    loop = asyncio.get_running_loop()
    for idx in range(50):
        await bus.publish(
            Signal(
                signal_type=SignalType.MARKET_OPPORTUNITY,
                priority=SignalPriority.MEDIUM,
                source_bot="bench",
                timestamp=datetime.now(),
                ttl=30,
                data={"idx": idx, "sent_ts": loop.time()},
            )
        )

    assert latencies_ms
    sorted_lats = sorted(latencies_ms)
    p95_idx = int(len(sorted_lats) * 0.95) - 1
    p95 = sorted_lats[max(0, p95_idx)]
    assert p95 < 200.0
