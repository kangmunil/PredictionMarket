"""Order fill reporting tests.

The CLOB client must report verified fill state instead of echoing the
requested size, and must not leave unfilled taker remainders resting.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.core.clob_client import PolyClient


class _DummyRestClient:
    def __init__(self, order_state=None, order_error=None):
        self.order_state = order_state
        self.order_error = order_error
        self.cancelled = []
        self.get_order_calls = 0

    def get_order_book(self, _token_id):
        return {
            "bids": [{"price": "0.4", "size": "10"}],
            "asks": [{"price": "0.5", "size": "10"}],
        }

    def create_order(self, order_args):
        return {"signed": order_args}

    def post_order(self, _signed):
        return {"orderID": "oid-1"}

    def get_order(self, _order_id):
        self.get_order_calls += 1
        if self.order_error:
            raise self.order_error
        return self.order_state

    def cancel(self, order_id):
        self.cancelled.append(order_id)


def _make_client(rest_client, cancel_unfilled=True):
    client = object.__new__(PolyClient)
    client.config = SimpleNamespace(
        DRY_RUN=False,
        CANCEL_UNFILLED_TAKER_ORDERS=cancel_unfilled,
    )
    client.orderbooks = {}
    client.rest_client = rest_client
    client.budget_manager = None
    client.strategy_name = "test"
    client.min_order_value = 1.0
    client.get_usdc_balance = AsyncMock(return_value=1000.0)
    return client


@pytest.mark.anyio
async def test_full_fill_reports_matched_size_and_price():
    rest = _DummyRestClient(order_state={"status": "matched", "size_matched": "10", "price": "0.5"})
    client = _make_client(rest)

    result = await client.place_limit_order_with_slippage_protection(
        "token_x", "BUY", size=10.0
    )

    assert result["orderID"] == "oid-1"
    assert result["filled"] == pytest.approx(10.0)
    assert result["price"] == pytest.approx(0.5)
    assert result["fill_verified"] is True
    assert rest.cancelled == []


@pytest.mark.anyio
async def test_partial_fill_reports_matched_size_and_cancels_remainder():
    rest = _DummyRestClient(order_state={"status": "matched", "size_matched": "4", "price": "0.5"})
    client = _make_client(rest)

    result = await client.place_limit_order_with_slippage_protection(
        "token_x", "BUY", size=10.0
    )

    assert result["filled"] == pytest.approx(4.0)
    assert rest.cancelled == ["oid-1"]


@pytest.mark.anyio
async def test_partial_fill_keeps_remainder_when_cancel_disabled():
    rest = _DummyRestClient(order_state={"status": "matched", "size_matched": "4", "price": "0.5"})
    client = _make_client(rest, cancel_unfilled=False)

    result = await client.place_limit_order_with_slippage_protection(
        "token_x", "BUY", size=10.0
    )

    assert result["filled"] == pytest.approx(4.0)
    assert rest.cancelled == []


@pytest.mark.anyio
async def test_unfilled_live_order_reports_zero_and_cancels():
    rest = _DummyRestClient(order_state={"status": "live", "size_matched": "0", "price": "0.5"})
    client = _make_client(rest)

    result = await client.place_limit_order_with_slippage_protection(
        "token_x", "BUY", size=10.0
    )

    assert result["filled"] == pytest.approx(0.0)
    assert result["status"] == "live"
    # One initial check plus one re-check before cancelling.
    assert rest.get_order_calls == 2
    assert rest.cancelled == ["oid-1"]


@pytest.mark.anyio
async def test_unverified_fill_falls_back_to_requested_size():
    rest = _DummyRestClient(order_error=RuntimeError("order lookup unavailable"))
    client = _make_client(rest)

    result = await client.place_limit_order_with_slippage_protection(
        "token_x", "BUY", size=10.0
    )

    assert result["filled"] == pytest.approx(10.0)
    assert result["fill_verified"] is False
    assert rest.cancelled == []


@pytest.mark.anyio
async def test_patient_order_reports_zero_fill_without_cancelling():
    rest = _DummyRestClient(order_state={"status": "live", "size_matched": "0", "price": "0.5"})
    client = _make_client(rest)

    result = await client.place_unprotected_aggressive_order(
        "token_x", "BUY", amount=5.0, target_price=0.5
    )

    assert result["filled"] == pytest.approx(0.0)
    assert rest.cancelled == []
