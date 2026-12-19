import pytest
import os
from datetime import datetime, timedelta
from unittest.mock import MagicMock, AsyncMock
from types import SimpleNamespace
from decimal import Decimal

import sys
from pathlib import Path
project_root = str(Path(__file__).parent.parent)
if project_root not in sys.path:
    sys.path.insert(0, project_root)

from src.strategies.trend_follower import SmartTrendFollower


class DummyBudgetManager:
    def __init__(self):
        self.requests = []
        self.releases = []

    async def request_allocation(self, strategy: str, amount: Decimal, priority: str = "normal"):
        alloc_id = f"alloc-{len(self.requests)}"
        self.requests.append((strategy, amount))
        return alloc_id

    async def release_allocation(self, strategy: str, allocation_id: str, amount: Decimal):
        self.releases.append((strategy, allocation_id, amount))


@pytest.mark.anyio
async def test_position_logic_enhancements():
    # Setup mocks
    client_mock = MagicMock()
    # Mocking get_real_market_price
    client_mock.get_real_market_price = AsyncMock()
    client_mock.get_all_positions = AsyncMock(return_value=[])
    client_mock.get_market_cached = AsyncMock(return_value={'question': 'Sync Question', 'condition_id': '0xSYNC'})
    client_mock.get_best_bid_price = MagicMock(return_value=0.0)
    client_mock.place_limit_order_with_slippage_protection = AsyncMock(return_value={"orderID": "test_order", "price": 0.5, "filled": 10})
    
    # Clean up any existing state file for test
    state_file = "data/trend_follower_state.json"
    if os.path.exists(state_file):
        os.remove(state_file)
        
    strategy = SmartTrendFollower(client=client_mock)
    strategy.config.DRY_RUN = True
    
    # Manually inject a position
    token_id = "test_token_123"
    strategy.active_positions[token_id] = {
        'entry_price': 0.10,
        'size': 100.0,
        'market_question': 'Test Market',
        'condition_id': '0xABC',
        'timestamp': datetime.now().isoformat(),
        'side': 'BUY',
        'strategy': 'scalp',
        'high_water_mark': 0.10
    }
    
    # 1. Test Partial Take Profit (PNL = 15% > 10%)
    client_mock.get_real_market_price.return_value = 0.115 # 15% gain
    await strategy._manage_positions()
    
    assert strategy.active_positions[token_id]['partial_exit_hit'] is True
    assert strategy.active_positions[token_id]['size'] == 50.0 # 50% sold
    
    # 2. Test Trailing Stop Adjustment (Price goes up to 0.12, PnL = 20% < 25%)
    # HWM should update from 0.115 to 0.12
    client_mock.get_real_market_price.return_value = 0.12
    await strategy._manage_positions()
    assert token_id in strategy.active_positions
    assert strategy.active_positions[token_id]['high_water_mark'] == 0.12
    
    # 3. Test Trailing Stop Trigger (Price drops 6% from 0.12 -> 0.112)
    # 0.112 / 0.12 = 0.933 (6.7% drop)
    client_mock.get_real_market_price.return_value = 0.112
    await strategy._manage_positions()
    
    # Position should be closed
    assert token_id not in strategy.active_positions
    
    # 4. Test Persistence
    # Create new position, save, reload
    token_2 = "token_persisted"
    strategy.active_positions[token_2] = {
        'entry_price': 0.50,
        'size': 10.0,
        'market_question': 'Persisted Market',
        'timestamp': datetime.now().isoformat(),
        'side': 'BUY',
        'high_water_mark': 0.50
    }
    strategy._save_state()
    
    new_strategy = SmartTrendFollower(client=client_mock)
    assert token_2 in new_strategy.active_positions
    assert new_strategy.active_positions[token_2]['size'] == 10.0
    
    # 5. Test Position Sync
    client_mock.get_all_positions.return_value = [
        {'asset_id': 'sync_token', 'size': '25.0', 'avgPrice': '0.30'}
    ]
    
    await strategy._sync_with_account()
    assert 'sync_token' in strategy.active_positions
    assert strategy.active_positions['sync_token']['size'] == 25.0
    assert strategy.active_positions['sync_token']['high_water_mark'] == 0.30
    
    print("\nAdvanced Position Management Verification successful!")


@pytest.mark.anyio
async def test_execute_trade_failure_does_not_create_live_position():
    client = MagicMock()
    client.place_limit_order_with_slippage_protection = AsyncMock(return_value={"orderID": "bad", "filled": 0, "price": 0.5})

    strategy = SmartTrendFollower(client=client)
    strategy.config.DRY_RUN = False
    budget = DummyBudgetManager()
    strategy.budget_manager = budget

    market = {
        "condition_id": "0xCOND",
        "conditionId": "0xCOND",
        "question": "Failure Case",
    }
    impact = SimpleNamespace(suggested_price=0.5, current_price=0.5)

    await strategy._execute_trend_trade("0xTOKEN", "BUY", market, impact)

    assert "0xTOKEN" not in strategy.active_positions
    assert strategy._is_cooldown("0xCOND")
    assert budget.requests
    assert len(budget.releases) == 1
    assert budget.releases[0][0] == "trend_follower"
    assert budget.releases[0][2] == Decimal("10.0")


@pytest.mark.anyio
async def test_full_close_releases_budget_allocation(tmp_path):
    client_mock = MagicMock()
    client_mock.get_real_market_price = AsyncMock(return_value=0.40)  # -20% => hard stop
    client_mock.get_best_bid_price = MagicMock(return_value=0.40)

    strategy = SmartTrendFollower(client=client_mock)
    strategy.config.DRY_RUN = True
    strategy.state_file = str(tmp_path / "trend_state.json")
    budget = DummyBudgetManager()
    strategy.budget_manager = budget
    strategy.active_positions = {}

    token_id = "close_token"
    strategy.active_positions[token_id] = {
        'entry_price': 0.50,
        'size': 20.0,
        'market_question': 'Close Me',
        'condition_id': '0xCLOSE',
        'timestamp': datetime.now().isoformat(),
        'side': 'BUY',
        'strategy': 'trend',
        'high_water_mark': 0.50,
        'alloc_id': 'alloc-close',
        'alloc_amount': '10',
    }

    await strategy._manage_positions()

    assert token_id not in strategy.active_positions
    assert budget.releases == [("trend_follower", "alloc-close", Decimal("0"))]


def test_max_position_initialized_from_config(monkeypatch):
    monkeypatch.setenv("MAX_POSITION_SIZE", "42.5")
    strategy = SmartTrendFollower(client=MagicMock())
    assert strategy.max_position == 42.5


def test_trend_follower_cooldown_is_one_hour():
    strategy = SmartTrendFollower(client=MagicMock())
    assert strategy.cooldown_duration == timedelta(hours=1)
