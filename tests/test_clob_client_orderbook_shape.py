from types import SimpleNamespace

import pytest
import json

from src.core.clob_client import PolyClient, LocalOrderBook


class _ObjLevel:
    def __init__(self, price, size):
        self.price = price
        self.size = size


@pytest.mark.anyio
async def test_normalize_orderbook_levels_supports_various_shapes():
    dict_levels = [
        {"price": "0.41", "size": "5"},
        {"p": 0.42, "s": "6"},
    ]
    tuple_levels = [(0.43, 7), ("0.44", "8")]
    obj_levels = [_ObjLevel("0.45", 9), _ObjLevel(0.46, "10")]
    mapping_level = {"0.47": "11", "0.48": "12"}

    assert PolyClient._normalize_orderbook_levels(dict_levels) == [
        (0.41, 5.0),
        (0.42, 6.0),
    ]
    assert PolyClient._normalize_orderbook_levels(tuple_levels) == [
        (0.43, 7.0),
        (0.44, 8.0),
    ]
    assert PolyClient._normalize_orderbook_levels(obj_levels) == [
        (0.45, 9.0),
        (0.46, 10.0),
    ]
    # Mapping payload should be interpreted as {price: size}.
    assert PolyClient._normalize_orderbook_levels(mapping_level) == [
        (0.47, 11.0),
        (0.48, 12.0),
    ]


@pytest.mark.anyio
async def test_real_market_price_uses_rest_orderbook_any_shape():
    class DummyRestClient:
        def get_order_book(self, _token_id):
            return {
                "asks": [{"price": "0.52", "size": "9"}],
                "bids": [_ObjLevel("0.48", 6)],
            }

    client = object.__new__(PolyClient)
    client.orderbooks = {}
    client.price_history_api = None
    client.rest_client = DummyRestClient()

    mid_price = await client.get_real_market_price("token_1", condition_id=None)

    assert mid_price == pytest.approx((0.48 + 0.52) / 2.0)


@pytest.mark.anyio
async def test_place_limit_order_with_slippage_protection_orderbook_objects_safe():
    class DummyRestClient:
        def get_order_book(self, _token_id):
            return {
                "asks": [_ObjLevel("0.51", "100.0")],
                "bids": [_ObjLevel("0.49", "80.0")],
            }

    client = object.__new__(PolyClient)
    client.orderbooks = {}
    client.rest_client = DummyRestClient()
    client.config = SimpleNamespace(DRY_RUN=False)
    client.min_order_value = 1.0
    client.budget_manager = None
    client.strategy_name = "test"
    async def fake_place_limit_order(token_id, side, price, shares):
        return f"{token_id}_{side}"
    client.place_limit_order = fake_place_limit_order

    result = await client.place_limit_order_with_slippage_protection(
        token_id="token_2",
        side="BUY",
        amount=10.0,
    )

    assert result is not None
    assert result["orderID"] == "token_2_BUY"
    assert result["filled"] > 0.0


@pytest.mark.anyio
async def test_handle_ws_book_event_supports_various_level_shapes():
    client = object.__new__(PolyClient)
    client.orderbooks = {"token_ws": LocalOrderBook("token_ws")}
    client.callbacks = {}
    client.signal_bus = None

    ws_event = {
        "event_type": "book",
        "asset_id": "token_ws",
        "bids": [{"price": "0.48", "size": "12"}, [0.47, 5]],
        "asks": [{"p": "0.52", "s": "9"}, (0.53, 4)],
    }

    await client._handle_ws_message(json.dumps(ws_event))

    book = client.orderbooks["token_ws"]
    assert book.get_best_bid() == (0.48, 12.0)
    assert book.get_best_ask() == (0.52, 9.0)


def test_avg_price_for_shares_uses_taker_side():
    book = LocalOrderBook("token_avg")
    # Asks (what a buyer pays)
    book.update("SELL", 0.50, 100)
    book.update("SELL", 0.60, 100)
    # Bids (what a seller receives)
    book.update("BUY", 0.40, 100)
    book.update("BUY", 0.30, 100)

    # BUY consumes asks from the cheapest price up.
    assert book.get_avg_price_for_shares("BUY", 150) == pytest.approx(
        (100 * 0.50 + 50 * 0.60) / 150
    )
    # SELL consumes bids from the highest price down.
    assert book.get_avg_price_for_shares("SELL", 150) == pytest.approx(
        (100 * 0.40 + 50 * 0.30) / 150
    )
    # Insufficient depth on the taker side.
    assert book.get_avg_price_for_shares("BUY", 500) == 0.0


def test_max_shares_within_price_respects_taker_limit():
    book = LocalOrderBook("token_max")
    book.update("SELL", 0.50, 100)
    book.update("SELL", 0.60, 100)

    # 200 shares average 0.55 exactly.
    assert book.get_max_shares_within_price("BUY", 0.55) == pytest.approx(200)
    # (100*0.5 + 0.6x) / (100+x) = 0.52 -> x = 25 -> 125 shares.
    assert book.get_max_shares_within_price("BUY", 0.52) == pytest.approx(125)
    # Limit below the best ask yields nothing.
    assert book.get_max_shares_within_price("BUY", 0.40) == 0.0
