import pytest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, AsyncMock

import sys
from pathlib import Path
project_root = str(Path(__file__).parent.parent)
if project_root not in sys.path:
    sys.path.insert(0, project_root)

from src.strategies.trend_follower import SmartTrendFollower


@pytest.mark.anyio
async def test_expiry_validation():
    # Setup mocks
    client_mock = MagicMock()
    client_mock.place_limit_order_with_slippage_protection = AsyncMock(return_value={"orderID": "dry"})
    
    # Instantiate strategy
    strategy = SmartTrendFollower(client=client_mock)
    strategy.config.DRY_RUN = True
    strategy.gamma = gamma_mock = AsyncMock()
    strategy.signal_bus = AsyncMock()
    
    # Setup markets with valid CLOB data
    past_market = {
        'id': 'm1',
        'question': 'Past Market',
        'end_date': (datetime.now() - timedelta(hours=1)).isoformat(),
        'condition_id': '0x1',
        'active': True,
        'tags': ['Crypto'],
        'clobTokenIds': ['t1_yes', 't1_no'],
        'tokens': [{'outcome': 'Yes'}, {'outcome': 'No'}]
    }
    
    near_market = {
        'id': 'm2',
        'question': 'Near Market',
        'end_date': (datetime.now() + timedelta(hours=1)).isoformat(),
        'condition_id': '0x2',
        'active': True,
        'tags': ['Crypto'],
        'clobTokenIds': ['t2_yes', 't2_no'],
        'tokens': [{'outcome': 'Yes'}, {'outcome': 'No'}]
    }
    
    safe_market = {
        'id': 'm3',
        'question': 'Safe Market',
        'end_date': (datetime.now() + timedelta(days=1)).isoformat(),
        'condition_id': '0x3',
        'active': True,
        'tags': ['Crypto'],
        'clobTokenIds': ['t3_yes', 't3_no'],
        'tokens': [{'outcome': 'Yes'}, {'outcome': 'No'}]
    }

    low_price_market = {
        'id': 'm4',
        'question': 'Low Price Market',
        'end_date': (datetime.now() + timedelta(days=1)).isoformat(),
        'condition_id': '0x4',
        'active': True,
        'tags': ['Crypto'],
        'clobTokenIds': ['t4_yes', 't4_no'],
        'tokens': [{'outcome': 'Yes'}, {'outcome': 'No'}]
    }
    
    # Restrict scan input to known markets for deterministic assertions
    strategy.crypto_filter.get_active_crypto_15min_markets = AsyncMock(
        return_value=[past_market, near_market, safe_market, low_price_market]
    )
    gamma_mock.get_active_markets.return_value = []
    
    # Mock history API
    strategy.history_api = AsyncMock()
    
    # Side effect for history API to simulate different prices
    async def history_side_effect(condition_id, **kwargs):
        if condition_id == '0x4': # Low price floor, should be rejected
            return ([
                {'price': 0.001, 'timestamp': datetime.now() - timedelta(minutes=10)},
                {'price': 0.001, 'timestamp': datetime.now() - timedelta(minutes=5)},
                {'price': 0.0015, 'timestamp': datetime.now() - timedelta(minutes=4)},
                {'price': 0.0017, 'timestamp': datetime.now() - timedelta(minutes=2)},
                {'price': 0.002, 'timestamp': datetime.now()} # 100% momentum but price < 0.02
            ], "mcp")
        if condition_id == '0x3': # Safe price + momentum, should enter
            return ([
                {'price': 0.1, 'timestamp': datetime.now() - timedelta(minutes=10)},
                {'price': 0.1, 'timestamp': datetime.now() - timedelta(minutes=5)},
                {'price': 0.11, 'timestamp': datetime.now() - timedelta(minutes=4)},
                {'price': 0.12, 'timestamp': datetime.now() - timedelta(minutes=2)},
                {'price': 0.2, 'timestamp': datetime.now()} # Momentum!
            ], "mcp")
        # Flat/no-momentum paths
        return ([
            {'price': 0.2, 'timestamp': datetime.now() - timedelta(minutes=10)},
            {'price': 0.2, 'timestamp': datetime.now() - timedelta(minutes=5)},
            {'price': 0.2, 'timestamp': datetime.now() - timedelta(minutes=4)},
            {'price': 0.2, 'timestamp': datetime.now() - timedelta(minutes=2)},
            {'price': 0.2, 'timestamp': datetime.now()},
        ], "mcp")

    strategy.history_api.get_history_with_source.side_effect = history_side_effect
    
    # Run scan
    await strategy._scan_scalp_candidates()
    assert "t3_yes" in strategy.active_positions
    assert "t4_yes" not in strategy.active_positions
    
    print("\nExpiry and Price Floor validation test completed successfully")


@pytest.mark.anyio
async def test_scap_entry_does_not_create_position_on_order_failure():
    client_mock = MagicMock()
    client_mock.get_real_market_price = AsyncMock()
    client_mock.get_all_positions = AsyncMock(return_value=[])
    client_mock.place_limit_order_with_slippage_protection = AsyncMock(return_value=None)
    client_mock.min_order_value = 5.0
    client_mock.get_market_cached = AsyncMock(return_value={'question': 'Failure Market', 'condition_id': '0xFAIL'})
    client_mock.get_best_bid_price = MagicMock(return_value=0.0)

    strategy = SmartTrendFollower(client=client_mock)
    strategy.config.DRY_RUN = False
    strategy.history_api = AsyncMock()
    strategy.history_api.get_history_with_source.return_value = (
        [
            {'price': 0.10, 'timestamp': datetime.now() - timedelta(minutes=10)},
            {'price': 0.10, 'timestamp': datetime.now() - timedelta(minutes=8)},
            {'price': 0.10, 'timestamp': datetime.now() - timedelta(minutes=6)},
            {'price': 0.105, 'timestamp': datetime.now() - timedelta(minutes=4)},
            {'price': 0.115, 'timestamp': datetime.now()},
        ],
        "mcp",
    )

    market = {
        "id": "m_fail",
        "question": "Failing Scalp Market",
        "end_date": (datetime.now() + timedelta(days=1)).isoformat(),
        "condition_id": "0xFAIL",
        "active": True,
        "tags": ["Crypto"],
        "clobTokenIds": ["fail_yes", "fail_no"],
        "tokens": [{"outcome": "Yes"}, {"outcome": "No"}],
    }

    await strategy._analyze_scalp_candidate(market)

    assert "fail_yes" not in strategy.active_positions
    assert "0xFAIL" in strategy.cooldowns


@pytest.mark.anyio
async def test_manage_positions_keeps_position_on_close_order_parse_failure():
    client = MagicMock()
    client.get_real_market_price = AsyncMock(return_value=0.25)
    client.get_order_book = AsyncMock(return_value={"bids": [{"size": 20.0}], "asks": [{"size": 20.0}]})
    client.place_limit_order_with_slippage_protection = AsyncMock(return_value={"orderID": "bad", "filled": 0, "price": 0.0})
    client.min_order_value = 5.0

    strategy = SmartTrendFollower(client=client)
    strategy.config.DRY_RUN = False
    token = "close_fail_token"
    strategy.active_positions[token] = {
        "entry_price": 0.1,
        "size": 40.0,
        "market_question": "Close Failure Market",
        "condition_id": "0xCLOSE",
        "timestamp": datetime.now().isoformat(),
        "side": "BUY",
        "strategy": "test",
        "high_water_mark": 0.1,
    }

    await strategy._manage_positions()

    assert token in strategy.active_positions
    assert strategy.active_positions[token]["size"] == 40.0
    assert strategy._is_close_cooldown(token)
