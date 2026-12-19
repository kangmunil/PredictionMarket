import asyncio
from unittest.mock import AsyncMock

import pytest

from src.news.news_scalper_optimized import OptimizedNewsScalper


@pytest.mark.anyio
async def test_news_scalper_run_skips_realtime_stream_when_disabled():
    """When realtime stream is disabled, run() should not start the background stream task."""
    scalper = OptimizedNewsScalper(
        news_api_key="test-key",
        tree_news_api_key="tree-key",
        clob_client=AsyncMock(),
        dry_run=True,
        use_rag=False,
        enable_realtime_stream=False,
    )

    scalper.warmup = AsyncMock()
    scalper._check_news_parallel = AsyncMock()
    scalper._monitor_positions = AsyncMock()
    scalper._print_stats = lambda: None
    scalper._run_news_stream = AsyncMock()

    try:
        await asyncio.wait_for(
            scalper.run(keywords=["bitcoin"], check_interval=2, max_runtime=1),
            timeout=5,
        )
    except asyncio.TimeoutError:
        # Defensive timeout: the run loop should finish before this under max_runtime.
        pytest.fail("NewsScalper run did not terminate under max_runtime")

    scalper._run_news_stream.assert_not_awaited()
