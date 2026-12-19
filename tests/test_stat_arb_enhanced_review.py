import asyncio
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

from src.strategies.stat_arb_enhanced import EnhancedStatArbStrategy, PairMetrics


class DummyDecisionLogger:
    async def log_decision(self, **kwargs):
        return None


class DummyClosable:
    def __init__(self):
        self.closed = False

    async def close(self):
        self.closed = True


class DummyPnLTracker:
    def __init__(self):
        self.entries = []
        self.exits = []

    def record_entry(
        self,
        strategy,
        token_id,
        side,
        price,
        size=None,
        metadata=None,
        *,
        notional_usd=None,
        shares=None,
    ):
        tid = f"tid_{len(self.entries) + 1}"
        notional = notional_usd if notional_usd is not None else size
        self.entries.append(
            {
                "trade_id": tid,
                "strategy": strategy,
                "token_id": token_id,
                "side": side,
                "price": price,
                "size": notional,
                "shares": shares,
                "metadata": metadata or {},
            }
        )
        return tid

    def record_exit(self, trade_id, exit_price, reason):
        self.exits.append(
            {
                "trade_id": trade_id,
                "exit_price": exit_price,
                "reason": reason,
            }
        )


class DummyClient:
    def __init__(self, dry_run: bool):
        self.config = SimpleNamespace(DRY_RUN=dry_run)
        self.swarm_system = None
        self._order_results = []

    def set_order_results(self, order_results):
        self._order_results = list(order_results)

    def get_yes_token_id(self, condition_id: str):
        return f"{condition_id}_YES"

    async def get_market_cached(self, condition_id: str):
        # Keep expiry far enough to avoid aggression stage distortions in tests.
        return {"end_date": "2026-12-31T00:00:00Z"}

    def get_best_ask_price(self, token_id: str):
        return 0.55

    def get_best_bid_price(self, token_id: str):
        return 0.45

    async def get_real_market_price(self, token_id: str, condition_id: str = None):
        return 0.50

    async def place_market_order(self, token_id: str, side: str, size: float):
        if self._order_results:
            return self._order_results.pop(0)
        return {"orderID": f"fallback_{token_id}_{side}", "price": 0.50, "filled": 1.0}

    async def place_limit_order_with_slippage_protection(
        self,
        token_id: str,
        side: str,
        amount: float = 0.0,
        size: float = 0.0,
        max_slippage_pct: float = 1.0,
        priority: str = "normal",
        target_price: float = None,
    ):
        return await self.place_market_order(token_id, side, size)


class DummyPriceAPI:
    def __init__(self):
        self._history_source_cache = {}

    async def get_history_with_source(self, condition_id: str, days: int, min_points: int = 10, market_data=None):
        raise RuntimeError("forced failure")

    def _generate_synthetic_history(self, condition_id: str, days: int):
        return [
            {"timestamp": datetime(2026, 1, 1, 0, 0, 0), "price": 0.5},
            {"timestamp": datetime(2026, 1, 1, 1, 0, 0), "price": 0.5},
        ]


class TestStatArbEnhancedReview(unittest.IsolatedAsyncioTestCase):
    def _build_strategy(self, dry_run: bool):
        client = DummyClient(dry_run=dry_run)
        strategy = EnhancedStatArbStrategy(client=client)
        strategy.decision_logger = DummyDecisionLogger()
        strategy.gamma = DummyClosable()
        return strategy, client

    async def test_signal_includes_category(self):
        strategy, _ = self._build_strategy(dry_run=True)
        strategy.add_pair("cid_a", "cid_b", "BTC_ETH_15m_Live", "crypto_15m")

        metrics = PairMetrics(
            correlation=0.9,
            cointegration_pvalue=0.02,
            half_life=1.0,
            spread_mean=0.0,
            spread_std=0.1,
            current_z_score=2.2,
            is_cointegrated=True,
        )

        signal = strategy.generate_entry_signal("BTC_ETH_15m_Live", metrics)
        self.assertIsNotNone(signal)
        self.assertEqual(signal.category, "crypto_15m")

    async def test_add_pair_updates_rollover_and_clears_cache(self):
        strategy, _ = self._build_strategy(dry_run=True)
        changed = strategy.add_pair("cid_old_a", "cid_old_b", "BTC_ETH_15m_Live", "crypto_15m")
        self.assertTrue(changed)

        strategy.pair_metrics_cache["BTC_ETH_15m_Live"] = "cached"
        strategy.last_analysis["BTC_ETH_15m_Live"] = datetime.now()

        changed_rollover = strategy.add_pair("cid_new_a", "cid_new_b", "BTC_ETH_15m_Live", "crypto_15m")
        self.assertTrue(changed_rollover)
        self.assertEqual(len(strategy.pairs), 1)
        self.assertEqual(strategy.pairs[0][0], "cid_new_a")
        self.assertEqual(strategy.pairs[0][1], "cid_new_b")
        self.assertNotIn("BTC_ETH_15m_Live", strategy.pair_metrics_cache)
        self.assertNotIn("BTC_ETH_15m_Live", strategy.last_analysis)

    async def test_analysis_interval_short_for_15m(self):
        strategy, _ = self._build_strategy(dry_run=True)
        self.assertEqual(
            strategy._analysis_interval_for_pair("BTC_ETH_15m_Live", "crypto_15m"),
            timedelta(minutes=5),
        )
        self.assertEqual(
            strategy._analysis_interval_for_pair("Regular_Pair", "crypto"),
            timedelta(hours=1),
        )

    async def test_execute_and_close_use_fill_prices_for_pnl(self):
        strategy, client = self._build_strategy(dry_run=False)
        pnl_tracker = DummyPnLTracker()
        strategy.pnl_tracker = pnl_tracker
        strategy.add_pair("cid_a", "cid_b", "PAIR_A_B", "crypto")

        metrics = PairMetrics(
            correlation=0.85,
            cointegration_pvalue=0.03,
            half_life=1.2,
            spread_mean=0.0,
            spread_std=0.2,
            current_z_score=2.0,
            is_cointegrated=True,
        )
        signal = strategy.generate_entry_signal("PAIR_A_B", metrics)
        self.assertIsNotNone(signal)

        client.set_order_results(
            [
                {"orderID": "entry_a", "price": 0.61, "filled": 0.61},
                {"orderID": "entry_b", "price": 0.39, "filled": 0.39},
            ]
        )
        await strategy.execute_entry(signal)
        self.assertEqual(len(pnl_tracker.entries), 2)
        self.assertAlmostEqual(pnl_tracker.entries[0]["price"], 0.61, places=6)
        self.assertAlmostEqual(pnl_tracker.entries[1]["price"], 0.39, places=6)
        
        client.set_order_results(
            [
                {"orderID": "close_a", "price": 0.57, "filled": 0.61},
                {"orderID": "close_b", "price": 0.43, "filled": 0.39},
            ]
        )
        await strategy.close_position("PAIR_A_B", "unit-test-close")
        self.assertEqual(len(pnl_tracker.exits), 2)
        self.assertAlmostEqual(pnl_tracker.exits[0]["exit_price"], 0.57, places=6)
        self.assertAlmostEqual(pnl_tracker.exits[1]["exit_price"], 0.43, places=6)

    async def test_execute_entry_aborts_on_invalid_order_response(self):
        strategy, client = self._build_strategy(dry_run=False)
        strategy.pnl_tracker = DummyPnLTracker()
        strategy.add_pair("cid_a", "cid_b", "PAIR_BAD", "crypto")
        signal = strategy.generate_entry_signal(
            "PAIR_BAD",
            PairMetrics(
                correlation=0.7,
                cointegration_pvalue=0.03,
                half_life=1.0,
                spread_mean=0.0,
                spread_std=0.2,
                current_z_score=2.0,
                is_cointegrated=True,
            ),
        )
        self.assertIsNotNone(signal)
        # Missing filled and order_id/size makes execution unsafe
        client.set_order_results([{"price": 0.61}, {"price": 0.39}])
        await strategy.execute_entry(signal)
        self.assertEqual(len(strategy.pnl_tracker.entries), 0)
        self.assertFalse(strategy.active_positions.get("PAIR_BAD"))

    async def test_close_position_aborts_when_live_close_response_invalid(self):
        strategy, client = self._build_strategy(dry_run=False)
        strategy.pnl_tracker = DummyPnLTracker()
        strategy.add_pair("cid_a", "cid_b", "PAIR_CLOSE_BAD", "crypto")

        metrics = PairMetrics(
            correlation=0.7,
            cointegration_pvalue=0.03,
            half_life=1.0,
            spread_mean=0.0,
            spread_std=0.2,
            current_z_score=2.0,
            is_cointegrated=True,
        )
        signal = strategy.generate_entry_signal("PAIR_CLOSE_BAD", metrics)
        self.assertIsNotNone(signal)

        client.set_order_results(
            [
                {"orderID": "entry_a", "price": 0.61, "filled": 0.61},
                {"orderID": "entry_b", "price": 0.39, "filled": 0.39},
            ]
        )
        await strategy.execute_entry(signal)
        self.assertEqual(len(strategy.pnl_tracker.entries), 2)
        self.assertIn("PAIR_CLOSE_BAD", strategy.active_positions)

        # Close responses are invalid -> keep position open
        client.set_order_results([{"price": 0.0}, {"orderID": "close_b", "filled": 0.39}])
        await strategy.close_position("PAIR_CLOSE_BAD", "close invalid")
        self.assertIn("PAIR_CLOSE_BAD", strategy.active_positions)
        self.assertEqual(len(strategy.pnl_tracker.exits), 0)

    async def test_scan_blocks_entry_when_synthetic_history_detected(self):
        strategy, _ = self._build_strategy(dry_run=True)
        strategy.block_synthetic_history = True
        strategy.add_pair("cid_a", "cid_b", "PAIR_SYNTH", "crypto")
        strategy.pair_metrics_cache["PAIR_SYNTH"] = PairMetrics(
            correlation=0.8,
            cointegration_pvalue=0.02,
            half_life=1.0,
            spread_mean=0.0,
            spread_std=0.1,
            current_z_score=2.5,
            is_cointegrated=True,
        )
        strategy._get_history_source = lambda cid: "SYNTHETIC" if cid == "cid_a" else "MCP"
        strategy.execute_entry = AsyncMock()

        await strategy.scan_for_entries()

        strategy.execute_entry.assert_not_awaited()

    async def test_scan_blocks_entry_when_history_source_missing(self):
        strategy, _ = self._build_strategy(dry_run=True)
        strategy.block_synthetic_history = True
        strategy.add_pair("cid_a", "cid_b", "PAIR_MISSING", "crypto")
        strategy.pair_metrics_cache["PAIR_MISSING"] = PairMetrics(
            correlation=0.8,
            cointegration_pvalue=0.02,
            half_life=1.0,
            spread_mean=0.0,
            spread_std=0.1,
            current_z_score=2.5,
            is_cointegrated=True,
        )
        strategy._get_history_source = lambda cid: "MISSING" if cid == "cid_a" else "MCP"
        strategy.execute_entry = AsyncMock()

        await strategy.scan_for_entries()

        strategy.execute_entry.assert_not_awaited()

    async def test_proxy_pair_selection_applies_expiry_diff_filter(self):
        strategy, _ = self._build_strategy(dry_run=True)
        strategy.proxy_max_expiry_diff_hours = 12
        markets = [
            {
                "question": "Bitcoin ETF approval this week?",
                "slug": "bitcoin-etf-week",
                "conditionId": "cid_hi",
                "volume": 10000,
                "end_date": "2026-03-01T00:00:00Z",
            },
            {
                "question": "BTC proxy far expiry candidate",
                "slug": "btc-proxy-far",
                "conditionId": "cid_far",
                "volume": 9000,
                "end_date": "2026-03-02T06:00:00Z",
            },
            {
                "question": "Bitcoin correlated move proxy",
                "slug": "bitcoin-correlated-proxy",
                "conditionId": "cid_ok",
                "volume": 8000,
                "end_date": "2026-03-01T08:00:00Z",
            },
        ]

        selected = strategy._select_proxy_pair(markets, ["bitcoin", "btc", "etf"])
        self.assertIsNotNone(selected)

        _, cid_a, _, cid_b, expiry_diff_hours = selected
        self.assertEqual({cid_a, cid_b}, {"cid_hi", "cid_ok"})
        self.assertLessEqual(expiry_diff_hours, 12.0)

    async def test_proxy_pair_selection_deterministic_tiebreak(self):
        strategy, _ = self._build_strategy(dry_run=True)
        strategy.proxy_max_expiry_diff_hours = 12
        markets = [
            {
                "question": "BTC proxy alpha",
                "slug": "btc-proxy-alpha",
                "conditionId": "cid_c",
                "volume": 1000,
                "end_date": "2026-03-01T00:00:00Z",
            },
            {
                "question": "BTC proxy bravo",
                "slug": "btc-proxy-bravo",
                "conditionId": "cid_b",
                "volume": 1000,
                "end_date": "2026-03-01T00:00:00Z",
            },
            {
                "question": "BTC proxy charlie",
                "slug": "btc-proxy-charlie",
                "conditionId": "cid_a",
                "volume": 1000,
                "end_date": "2026-03-01T00:00:00Z",
            },
        ]

        _, first_cid, _, second_cid, _ = strategy._select_proxy_pair(markets, ["btc"])

        self.assertEqual((first_cid, second_cid), ("cid_a", "cid_b"))

    async def test_proxy_pair_selection_tie_break_with_identical_metrics(self):
        strategy, _ = self._build_strategy(dry_run=True)
        strategy.proxy_max_expiry_diff_hours = 12
        markets = [
            {
                "question": "BTC proxy delta",
                "slug": "btc-proxy-delta",
                "conditionId": "cid_c",
                "volume": 1500,
                "end_date": "2026-03-01T00:00:00Z",
            },
            {
                "question": "BTC proxy beta",
                "slug": "btc-proxy-beta",
                "conditionId": "cid_b",
                "volume": 1500,
                "end_date": "2026-03-01T00:00:00Z",
            },
            {
                "question": "BTC proxy alpha",
                "slug": "btc-proxy-alpha",
                "conditionId": "cid_a",
                "volume": 1500,
                "end_date": "2026-03-01T00:00:00Z",
            },
            {
                "question": "BTC proxy epsilon",
                "slug": "btc-proxy-epsilon",
                "conditionId": "cid_x",
                "volume": 1200,
                "end_date": "2026-03-01T00:00:00Z",
            },
        ]

        _, first_cid, _, second_cid, _ = strategy._select_proxy_pair(markets, ["btc"])

        self.assertEqual((first_cid, second_cid), ("cid_a", "cid_b"))

    async def test_fetch_fallback_records_synthetic_source(self):
        strategy, _ = self._build_strategy(dry_run=True)
        strategy._price_api = DummyPriceAPI()

        points = await strategy.fetch_historical_prices("cid_fail", 1)
        self.assertEqual(len(points), 2)
        self.assertEqual(strategy._get_history_source("cid_fail"), "SYNTHETIC_FALLBACK")

    async def test_15m_pair_selection_uses_latest_expiry(self):
        strategy, _ = self._build_strategy(dry_run=True)
        markets = [
            {
                "question": "BTC 15m near term",
                "slug": "btc-15m-a",
                "conditionId": "cid_old",
                "end_date": "2026-03-01T00:00:00Z",
            },
            {
                "question": "Bitcoin 15m latest",
                "slug": "bitcoin-15m-latest",
                "conditionId": "cid_new",
                "end_date": "2026-03-01T06:00:00Z",
            },
        ]

        selected = strategy._select_latest_15m_market(markets, "bitcoin", "15m")
        self.assertIsNotNone(selected)
        selected_cid, selected_market = selected
        self.assertEqual(selected_cid, "cid_new")
        self.assertEqual(selected_market["conditionId"], "cid_new")

    async def test_15m_pair_selection_deterministic_tiebreak(self):
        strategy, _ = self._build_strategy(dry_run=True)
        markets = [
            {
                "question": "BTC 15m close",
                "slug": "btc-15m-close",
                "conditionId": "cid_c",
                "volume": 900,
                "end_date": "2026-03-01T00:00:00Z",
            },
            {
                "question": "BTC 15m alpha",
                "slug": "btc-15m-alpha",
                "conditionId": "cid_a",
                "volume": 900,
                "end_date": "2026-03-01T00:00:00Z",
            },
            {
                "question": "Bitcoin 15m bravo",
                "slug": "btc-15m-bravo",
                "conditionId": "cid_b",
                "volume": 800,
                "end_date": "2026-03-01T00:00:00Z",
            },
        ]

        selected_cid, _ = strategy._select_latest_15m_market(markets, "btc", "15m")
        self.assertEqual(selected_cid, "cid_a")

    async def test_15m_pair_selection_deterministic_with_same_expiry_and_volume(self):
        strategy, _ = self._build_strategy(dry_run=True)
        markets = [
            {
                "question": "BTC 15m one",
                "slug": "btc-15m-one",
                "conditionId": "cid_c",
                "volume": 1200,
                "end_date": "2026-03-01T00:00:00Z",
            },
            {
                "question": "BTC 15m two",
                "slug": "btc-15m-two",
                "conditionId": "cid_b",
                "volume": 1200,
                "end_date": "2026-03-01T00:00:00Z",
            },
            {
                "question": "BTC 15m three",
                "slug": "btc-15m-three",
                "conditionId": "cid_a",
                "volume": 1200,
                "end_date": "2026-03-01T00:00:00Z",
            },
        ]

        selected_cid, _ = strategy._select_latest_15m_market(markets, "btc", "15m")
        self.assertEqual(selected_cid, "cid_a")

    def test_parse_order_response_accepts_dict_and_object_payloads(self):
        strategy, _ = self._build_strategy(dry_run=True)
        order_dict = {"id": "order-1", "size": 0.41, "price": "0.58"}
        order_obj = SimpleNamespace(orderID="order-2", filled=0.42, avg_price="0.57")
        nested_obj = SimpleNamespace(order=SimpleNamespace(order_id="order-3", filled="0.43", filled_price=0.56))

        parsed_dict = strategy._parse_order_response(order_dict)
        parsed_obj = strategy._parse_order_response(order_obj)
        parsed_nested = strategy._parse_order_response(nested_obj)

        self.assertEqual(parsed_dict["order_id"], "order-1")
        self.assertAlmostEqual(parsed_dict["filled"], 0.41)
        self.assertAlmostEqual(parsed_dict["price"], 0.58)

        self.assertEqual(parsed_obj["order_id"], "order-2")
        self.assertAlmostEqual(parsed_obj["filled"], 0.42)
        self.assertAlmostEqual(parsed_obj["price"], 0.57)

        self.assertEqual(parsed_nested["order_id"], "order-3")
        self.assertAlmostEqual(parsed_nested["filled"], 0.43)
        self.assertAlmostEqual(parsed_nested["price"], 0.56)

    async def test_shutdown_cancels_discovery_and_closes_clients(self):
        strategy, _ = self._build_strategy(dry_run=True)
        task = asyncio.create_task(asyncio.sleep(60))
        strategy.discover_task = task
        price_api = DummyClosable()
        strategy._price_api = price_api

        await strategy.shutdown()

        self.assertTrue(task.cancelled() or task.done())
        self.assertTrue(price_api.closed)
        self.assertTrue(strategy.gamma.closed)
        self.assertFalse(strategy.is_running)


if __name__ == "__main__":
    unittest.main()
