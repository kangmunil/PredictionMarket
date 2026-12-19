import logging
import os
from datetime import datetime
from typing import Dict, List, Optional
from collections import defaultdict, deque
from src.core.budget_manager import BudgetManager
from src.backtest.data_loader import DataLoader

logger = logging.getLogger(__name__)

class MockClient:
    """
    Simulates PolyClient behavior using historical data.
    """
    def __init__(self, price_feed: Dict[str, float]):
        self.price_feed = price_feed # Ref to current prices in engine
        self.orders = []
        self.config = type('Config', (), {'DRY_RUN': False, 'TAKER_FEE': 0.0, 'SLIPPAGE_BUFFER': 0.0})()
        
    def get_best_ask_price(self, token_id: str) -> float:
        return self.price_feed.get(token_id, 0.5)

    def get_best_bid_price(self, token_id: str) -> float:
        # Simulate spread
        return self.price_feed.get(token_id, 0.5) * 0.99

    async def place_limit_order(self, token_id: str, side: str, price: float, size: float) -> Optional[str]:
        # Assume fill if price matches (optimistic execution)
        current = self.price_feed.get(token_id)
        if current is None:
            return None
            
        filled = False
        if side.upper() == "BUY" and current <= price:
            filled = True
        elif side.upper() == "SELL" and current >= price:
            filled = True
            
        if filled:
            oid = f"mock_{len(self.orders)}_{int(datetime.now().timestamp())}"
            self.orders.append({
                "orderID": oid, "token_id": token_id, "side": side, 
                "price": price, "size": size, "filled": size, 
                "timestamp": datetime.now()
            })
            logger.info(f"✅ [MOCK FILL] {side} {token_id} @ {price:.3f} (Size: {size}) -> PnL Simulation")
            return oid
        
        return None

    async def get_usdc_balance(self) -> float:
        return 10000.0 # Mock balance

    async def get_order_status(self, order_id: str) -> str:
        return "FILLED" # Optimistic

class BacktestEngine:
    def __init__(self):
        self.data_loader = DataLoader()
        self.current_prices = {}
        self.client = MockClient(self.current_prices)
        self.budget_manager = BudgetManager(total_capital=1000.0)
        self.pnl = 0.0
        self.fee_bps = 10.0
        self.slippage_bps = 5.0

    async def run(self, strategy_class, token_id: str, days: int = 7, tags: List[str] = None):
        logger.info(f"🚀 Starting Backtest for {token_id}...")
        
        # 1. Load Data
        csv_path = await self.data_loader.download_history(token_id, days)
        if not csv_path:
            logger.error("No data available.")
            return None

        history = self.data_loader.load_data(token_id)
        if not history:
            return None

        # 2. Initialize Strategy with Mock Client
        strategy = strategy_class(client=self.client, budget_manager=self.budget_manager)
        
        # 3. Replay Loop
        start_equity = 1000.0 # From Mock Balance
        
        for point in history:
            ts = point['timestamp']
            price = point['price']
            
            # Update Simulated Market
            self.current_prices[token_id] = price
            
            # Tick Strategy (Simulation Hook)
            if hasattr(strategy, "on_tick"):
                 await strategy.on_tick(token_id, price, ts)
        
        # 4. Calculate Results (FIFO matching with fees/slippage)
        last_price = history[-1]['price']
        trades = list(self.client.orders)
        stats = self._evaluate_orders(trades=trades, last_price=last_price)
        net_pnl = stats["net_pnl"]
        win_rate = stats["win_rate"]
        roi = (net_pnl / start_equity) * 100 if start_equity > 0 else 0.0
        
        if tags is None:
            tags = ["backtest"]
            
        results = {
            "token_id": token_id,
            "days": days,
            "trades_count": len(trades),
            "win_rate": win_rate,
            "total_pnl": net_pnl,  # backward-compatible alias
            "gross_pnl": stats["gross_pnl"],
            "total_fees": stats["total_fees"],
            "total_slippage": stats["total_slippage"],
            "net_pnl": net_pnl,
            "profit_factor": stats["profit_factor"],
            "max_drawdown": stats["max_drawdown"],
            "expectancy": stats["expectancy"],
            "total_volume": stats["total_volume"],
            "roi_percent": roi,
            "final_equity": start_equity + net_pnl,
            "tags": tags
        }
        
        self.generate_report(results)
        self.export_for_specialist(results)
        return results

    def generate_report(self, results):
        report = f"""
        ========================================
        📊 BACKTEST REPORT: {results['token_id'][:10]}...
        ========================================
        Duration:     {results['days']} days
        Trades:       {results['trades_count']}
        Win Rate:     {results['win_rate']:.1f}%
        Net PnL:      ${results['net_pnl']:.2f}
        ProfitFactor: {results['profit_factor']:.2f}
        Max Drawdown: {results['max_drawdown']:.2f}
        Expectancy:   {results['expectancy']:.4f}
        ROI:          {results['roi_percent']:.2f}%
        Final Equity: ${results['final_equity']:.2f}
        ========================================
        """
        print(report)
        logger.info(report)

    def _evaluate_orders(self, trades: List[Dict], last_price: float) -> Dict[str, float]:
        long_inventory = defaultdict(deque)  # token_id -> deque[(qty, price)]
        short_inventory = defaultdict(deque)  # token_id -> deque[(qty, price)]
        realized_gross = 0.0
        realized_net = 0.0
        gross_profit = 0.0
        gross_loss = 0.0
        total_volume = 0.0
        total_fees = 0.0
        total_slippage = 0.0
        closed_trade_pnls: List[float] = []
        equity_curve = [0.0]

        fee_rate = self.fee_bps / 10000.0
        slip_rate = self.slippage_bps / 10000.0

        def close_fifo(open_lots: deque, qty: float, close_price: float, is_long: bool) -> float:
            remaining = qty
            pnl = 0.0
            while remaining > 0 and open_lots:
                lot_qty, lot_price = open_lots[0]
                take = min(remaining, lot_qty)
                if is_long:
                    pnl += (close_price - lot_price) * take
                else:
                    pnl += (lot_price - close_price) * take
                lot_qty -= take
                remaining -= take
                if lot_qty <= 1e-9:
                    open_lots.popleft()
                else:
                    open_lots[0] = (lot_qty, lot_price)
            return pnl, remaining

        for order in trades:
            token = str(order["token_id"])
            side = str(order["side"]).upper()
            qty = float(order.get("size", 0.0))
            if qty <= 0:
                continue

            raw_price = float(order["price"])
            exec_price = raw_price * (1.0 + slip_rate) if side == "BUY" else raw_price * (1.0 - slip_rate)
            slippage_cost = abs(exec_price - raw_price) * qty
            fee_cost = exec_price * qty * fee_rate
            total_slippage += slippage_cost
            total_fees += fee_cost
            total_volume += exec_price * qty

            if side == "BUY":
                pnl, rem = close_fifo(short_inventory[token], qty, exec_price, is_long=False)
                realized_gross += pnl
                if rem > 0:
                    long_inventory[token].append((rem, exec_price))
            else:
                pnl, rem = close_fifo(long_inventory[token], qty, exec_price, is_long=True)
                realized_gross += pnl
                if rem > 0:
                    short_inventory[token].append((rem, exec_price))

            realized_net = realized_gross - total_fees - total_slippage
            equity_curve.append(realized_net)
            if pnl != 0:
                closed_trade_pnls.append(pnl)
                if pnl > 0:
                    gross_profit += pnl
                else:
                    gross_loss += pnl

        # Mark-to-market unrealized
        unrealized = 0.0
        for token, lots in long_inventory.items():
            for qty, lot_price in lots:
                unrealized += (last_price - lot_price) * qty
        for token, lots in short_inventory.items():
            for qty, lot_price in lots:
                unrealized += (lot_price - last_price) * qty

        net_pnl = realized_net + unrealized
        gross_pnl = realized_gross + unrealized
        wins = sum(1 for x in closed_trade_pnls if x > 0)
        total_closed = len(closed_trade_pnls)
        win_rate = (wins / total_closed * 100.0) if total_closed > 0 else 0.0
        profit_factor = (gross_profit / abs(gross_loss)) if gross_loss < 0 else (float("inf") if gross_profit > 0 else 0.0)
        expectancy = (net_pnl / total_closed) if total_closed > 0 else 0.0

        peak = equity_curve[0]
        max_drawdown = 0.0
        for equity in equity_curve:
            peak = max(peak, equity)
            dd = peak - equity
            max_drawdown = max(max_drawdown, dd)

        return {
            "gross_pnl": gross_pnl,
            "net_pnl": net_pnl,
            "total_fees": total_fees,
            "total_slippage": total_slippage,
            "profit_factor": float(profit_factor),
            "expectancy": expectancy,
            "max_drawdown": max_drawdown,
            "win_rate": win_rate,
            "total_volume": total_volume,
        }

    def export_for_specialist(self, results):
        """Save results for MarketSpecialist (or other agents) to consume."""
        import json
        output_dir = "data/backtest_results"
        os.makedirs(output_dir, exist_ok=True)
        filename = f"{output_dir}/result_{results['token_id']}.json"
        
        with open(filename, 'w') as f:
            json.dump(results, f, indent=2)
        logger.info(f"💾 Results exported to {filename}")
