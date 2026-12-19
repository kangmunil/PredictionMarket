"""Budget allocation lifecycle tests.

Ensures allocations requested by strategies/clients are released on every
terminal path (success, failure, position close) so locked funds never leak.
"""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.core.clob_client import PolyClient
from src.strategies.spread_scalper import SpreadScalper


class DummyBudgetManager:
    def __init__(self):
        self.requests = []
        self.releases = []

    async def request_allocation(self, strategy, amount, priority="normal"):
        alloc_id = f"alloc-{len(self.requests)}"
        self.requests.append((strategy, Decimal(str(amount))))
        return alloc_id

    async def release_allocation(self, strategy, allocation_id, amount):
        self.releases.append((strategy, allocation_id, Decimal(str(amount))))


# ---------------------------------------------------------------------------
# SpreadScalper
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_spread_scalper_releases_allocation_when_quote_not_filled(monkeypatch):
    monkeypatch.setattr("random.random", lambda: 0.99)
    budget = DummyBudgetManager()
    scalper = SpreadScalper(client=MagicMock(), budget_manager=budget)
    scalper.config.DRY_RUN = True

    await scalper._place_maker_buy("token_a", 0.5)

    assert scalper.inventory == {}
    assert budget.releases == [("spread_scalper", "alloc-0", Decimal("0"))]


@pytest.mark.anyio
async def test_spread_scalper_releases_allocation_on_inventory_unwind(monkeypatch):
    monkeypatch.setattr("random.random", lambda: 0.0)
    budget = DummyBudgetManager()
    scalper = SpreadScalper(client=MagicMock(), budget_manager=budget)
    scalper.config.DRY_RUN = True

    await scalper._place_maker_buy("token_b", 0.5)
    assert "token_b" in scalper.inventory
    # Ownership moved to inventory: not released yet.
    assert budget.releases == []

    await scalper._force_close("token_b", scalper.inventory["token_b"]["size"])

    assert "token_b" not in scalper.inventory
    assert budget.releases == [("spread_scalper", "alloc-0", Decimal("0"))]


# ---------------------------------------------------------------------------
# PolyClient order placement
# ---------------------------------------------------------------------------

class _DummyRestClient:
    def __init__(self, post_result=None, post_error=None, batch_error=None):
        self.post_result = post_result
        self.post_error = post_error
        self.batch_error = batch_error

    def get_order_book(self, _token_id):
        return {
            "bids": [{"price": "0.4", "size": "10"}],
            "asks": [{"price": "0.6", "size": "10"}],
        }

    def create_order(self, order_args):
        return {"signed": order_args}

    def post_order(self, _signed):
        if self.post_error:
            raise self.post_error
        return self.post_result

    def create_batch_orders(self, _batch):
        if self.batch_error:
            raise self.batch_error
        return {"status": "OK"}


def _make_client(rest_client, budget):
    client = object.__new__(PolyClient)
    client.config = SimpleNamespace(DRY_RUN=False)
    client.rest_client = rest_client
    client.budget_manager = budget
    client.strategy_name = "test_strategy"
    client.min_order_value = 1.0
    client.get_usdc_balance = AsyncMock(return_value=1000.0)
    return client


@pytest.mark.anyio
async def test_place_limit_order_releases_allocation_on_success():
    budget = DummyBudgetManager()
    client = _make_client(_DummyRestClient(post_result={"orderID": "oid-1"}), budget)

    order_id = await client.place_limit_order("token_x", "BUY", 0.5, 10.0)

    assert order_id == "oid-1"
    assert budget.releases == [("test_strategy", "alloc-0", Decimal("5.0"))]


@pytest.mark.anyio
async def test_place_limit_order_releases_allocation_on_exception():
    budget = DummyBudgetManager()
    client = _make_client(_DummyRestClient(post_error=RuntimeError("boom")), budget)

    order_id = await client.place_limit_order("token_y", "BUY", 0.5, 10.0)

    assert order_id is None
    assert budget.releases == [("test_strategy", "alloc-0", Decimal("5.0"))]


@pytest.mark.anyio
async def test_place_batch_orders_releases_allocation_on_exception():
    budget = DummyBudgetManager()
    client = _make_client(_DummyRestClient(batch_error=RuntimeError("batch boom")), budget)

    result = await client.place_batch_market_orders(
        [{"token_id": "t1", "side": "BUY", "shares": 10.0, "price": 0.5}]
    )

    assert result is None
    assert budget.releases == [("test_strategy", "alloc-0", Decimal("5.0"))]
