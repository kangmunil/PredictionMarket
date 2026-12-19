"""
Unified P&L Logger
===================

Centralized tracker for realized Profit & Loss across all swarm strategies.
Tracks trade lifecycle (Entry -> Exit) and calculates performance metrics.

Author: Swarm Architect
Created: 2026-01-07
"""

import logging
import json
import os
from typing import Callable, Dict, List, Optional
from datetime import datetime
from dataclasses import dataclass, field
from src.core.health_monitor import PROM_TRADES, PROM_PNL_DAILY

logger = logging.getLogger(__name__)

@dataclass
class TradeEntry:
    trade_id: str
    strategy: str
    token_id: str
    side: str # BUY/SELL
    entry_price: float
    size: float  # Legacy alias for notional_usd
    notional_usd: float
    shares: float
    entry_time: datetime
    metadata: Dict = field(default_factory=dict)
    
@dataclass
class TradeExit:
    trade_id: str
    exit_price: float
    exit_time: datetime
    pnl_amount: float
    pnl_percent: float
    reason: str

@dataclass
class TradeResult:
    trade_id: str
    strategy: str
    net_pnl: float
    gross_pnl: float
    fees: float
    slippage: float
    holding_time_seconds: float
    pnl_percent: float
    include_in_kpi: bool
    reason: str

class PnLTracker:
    def __init__(self, trade_repository=None, trade_events_path: str = "data/trade_events.jsonl"):
        self.active_trades: Dict[str, TradeEntry] = {}
        self.history: List[Dict] = []
        self.total_realized_pnl = 0.0
        self.total_realized_pnl_kpi = 0.0
        self.strategy_pnl = {
            "arbhunter": 0.0,
            "statarb": 0.0,
            "elitemimic": 0.0,
            "news_scalper": 0.0
        }
        self.strategy_pnl_kpi = {
            "arbhunter": 0.0,
            "statarb": 0.0,
            "elitemimic": 0.0,
            "news_scalper": 0.0
        }
        self.trade_repository = trade_repository  # PostgreSQL persistence (optional)
        self.trade_events_path = trade_events_path
        self._trade_closed_hook: Optional[Callable[[str, float, float], None]] = None
        self._ensure_events_file_dir()

    def set_trade_closed_hook(self, hook: Callable[[str, float, float], None]):
        self._trade_closed_hook = hook

    def _ensure_events_file_dir(self):
        dir_path = os.path.dirname(self.trade_events_path)
        if dir_path:
            os.makedirs(dir_path, exist_ok=True)

    def _append_trade_event(self, event: Dict):
        try:
            with open(self.trade_events_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(event, ensure_ascii=False) + "\n")
        except Exception as exc:
            logger.debug(f"Failed to append trade event: {exc}")

    def record_entry(
        self,
        strategy: str,
        token_id: str,
        side: str,
        price: float,
        size: Optional[float] = None,
        metadata: Optional[Dict] = None,
        *,
        notional_usd: Optional[float] = None,
        shares: Optional[float] = None,
    ) -> str:
        """
        Record a new trade entry. Returns a trade_id.
        Standard Metadata Structure:
        {
            "thesis": {
                "entry_reason": str,
                "entry_conditions": dict,
                "exit_hypotheses": list,
                "expected_window": str
            },
            ... other fields ...
        }
        """
        price = float(price)
        notional = float(notional_usd) if notional_usd is not None else float(size or 0.0)
        share_count = float(shares) if shares is not None else (notional / price if price > 0 else 0.0)
        if notional <= 0 and share_count > 0:
            notional = share_count * price

        trade_id = f"{strategy}_{token_id}_{datetime.now().timestamp()}"
        entry = TradeEntry(
            trade_id=trade_id,
            strategy=strategy,
            token_id=token_id,
            side=side,
            entry_price=price,
            size=notional,
            notional_usd=notional,
            shares=share_count,
            entry_time=datetime.now(),
            metadata=metadata or {}
        )
        self.active_trades[trade_id] = entry
        
        thesis = entry.metadata.get("thesis", {})
        reason_str = thesis.get("entry_reason", "No reason provided")
        logger.info(
            f"📝 [PnL] Entry Recorded: {strategy} {side} {token_id[:10]} @ ${price:.3f} "
            f"(Notional ${notional:.2f}, Shares {share_count:.4f}) | Reason: {reason_str}"
        )

        self._append_trade_event(
            {
                "event": "entry",
                "timestamp": datetime.now().isoformat(),
                "trade_id": trade_id,
                "strategy": strategy,
                "token_id": token_id,
                "side": side,
                "entry_price": price,
                "notional_usd": notional,
                "shares": share_count,
                "metadata": metadata or {},
            }
        )
        
        return trade_id

    def record_existing_trade(
        self,
        strategy: str,
        token_id: str,
        side: str,
        price: float,
        size: float,
        metadata: Optional[Dict] = None,
        *,
        notional_usd: Optional[float] = None,
        shares: Optional[float] = None,
    ):
        """
        Hydrate an existing trade from API data (for restart persistence).
        """
        price = float(price)
        notional = float(notional_usd) if notional_usd is not None else float(size)
        share_count = float(shares) if shares is not None else (notional / price if price > 0 else 0.0)
        if notional <= 0 and share_count > 0:
            notional = share_count * price

        # Create a unique ID that persists (if possible) or new one
        trade_id = f"{strategy}_{token_id}_hydrated"
        entry = TradeEntry(
            trade_id=trade_id,
            strategy=strategy,
            token_id=token_id,
            side=side,
            entry_price=price,
            size=notional,
            notional_usd=notional,
            shares=share_count,
            entry_time=datetime.now(), # We don't know original time, use now
            metadata=metadata or {}
        )
        self.active_trades[trade_id] = entry
        return trade_id

    def record_exit(self, trade_id: str, exit_price: float, reason: str = "Signal Close") -> Optional[TradeResult]:
        """
        Record a trade exit and calculate P&L.
        """
        entry = self.active_trades.get(trade_id)
        if not entry:
            logger.warning(f"⚠️ [PnL] Exit for unknown trade: {trade_id}")
            return

        exit_price = float(exit_price)
        
        shares = entry.shares if entry.shares > 0 else (entry.size / entry.entry_price if entry.entry_price > 0 else 0)
        notional = entry.notional_usd if entry.notional_usd > 0 else entry.size
        
        if entry.side.upper() == "BUY":
            gross_pnl = (exit_price - entry.entry_price) * shares
        else:
            # If we "Sold" to open (Short), profit if price drops
            # PnL = (Entry - Exit) * Shares
            gross_pnl = (entry.entry_price - exit_price) * shares

        fee_rate = 0.001
        from src.core.config import Config
        cfg = Config()
        slippage_cost = 0.0
        
        # Apply Realism Penalties in Dry-Run
        if cfg.DRY_RUN:
            # 1. Trading Fees
            fee_rate = cfg.DRY_RUN_FEE_BPS / 10000.0
            fee_cost = notional * fee_rate * 2 # Round-trip
            
            # 2. Slippage Penalty (Reality Gap)
            slippage_rate = cfg.DRY_RUN_SLIPPAGE_BPS / 10000.0
            slippage_cost = notional * slippage_rate
            
            penalty = fee_cost + slippage_cost
            net_pnl = gross_pnl - penalty
            
            logger.info(f"⚖️ [PnL] Realism Penalty applied: -${penalty:.2f} (Fee: {cfg.DRY_RUN_FEE_BPS}bps, Slip: {cfg.DRY_RUN_SLIPPAGE_BPS}bps)")
        else:
            fee_cost = notional * fee_rate * 2
            net_pnl = gross_pnl - fee_cost

        pnl_percent = (net_pnl / notional) * 100 if notional > 0 else 0.0
        anomaly_flag = entry.entry_price < 0.01 and exit_price > 0.99
        include_in_kpi = not anomaly_flag

        # Update stats
        self.total_realized_pnl += net_pnl
        if include_in_kpi:
            self.total_realized_pnl_kpi += net_pnl
        if entry.strategy in self.strategy_pnl:
            self.strategy_pnl[entry.strategy] += net_pnl
            if include_in_kpi:
                self.strategy_pnl_kpi[entry.strategy] += net_pnl
        
        # Update Prometheus Metrics
        outcome = "ignored_anomaly" if not include_in_kpi else ("win" if net_pnl > 0 else "loss")
        PROM_TRADES.labels(strategy=entry.strategy, outcome=outcome).inc()
        PROM_PNL_DAILY.set(self.total_realized_pnl)

        # Archive
        record = {
            "trade_id": trade_id,
            "strategy": entry.strategy,
            "token_id": entry.token_id,
            "side": entry.side,
            "entry_price": entry.entry_price,
            "exit_price": exit_price,
            "size": entry.size,
            "notional_usd": notional,
            "shares": shares,
            "gross_pnl": gross_pnl,
            "fees": fee_cost,
            "slippage": slippage_cost,
            "pnl": net_pnl,
            "pnl_pct": pnl_percent,
            "include_in_kpi": include_in_kpi,
            "anomaly_flag": anomaly_flag,
            "entry_time": entry.entry_time.isoformat(),
            "exit_time": datetime.now().isoformat(),
            "reason": reason,
            "metadata": entry.metadata
        }
        self.history.append(record)
        del self.active_trades[trade_id]

        logger.info(
            f"💰 [PnL FINAL] {trade_id} | Side: {entry.side} | Entry: ${entry.entry_price:.3f} | "
            f"Exit: ${exit_price:.3f} | Net P&L: ${net_pnl:+.4f} ({pnl_percent:+.2f}%) "
            f"| Reason: {reason} | Total: ${self.total_realized_pnl:+.2f}"
        )

        self._append_trade_event(
            {
                "event": "exit",
                "timestamp": datetime.now().isoformat(),
                "trade_id": trade_id,
                "strategy": entry.strategy,
                "token_id": entry.token_id,
                "side": entry.side,
                "entry_price": entry.entry_price,
                "exit_price": exit_price,
                "notional_usd": notional,
                "shares": shares,
                "gross_pnl": gross_pnl,
                "fees": fee_cost,
                "slippage": slippage_cost,
                "net_pnl": net_pnl,
                "pnl_percent": pnl_percent,
                "include_in_kpi": include_in_kpi,
                "anomaly_flag": anomaly_flag,
                "reason": reason,
            }
        )

        if self._trade_closed_hook:
            try:
                self._trade_closed_hook(entry.strategy, net_pnl, pnl_percent)
            except Exception as exc:
                logger.debug(f"trade_closed_hook failed: {exc}")
        
        # Persist to PostgreSQL (Phase 4.3)
        if self.trade_repository:
            import asyncio
            asyncio.create_task(self.trade_repository.save_trade(record))

        return TradeResult(
            trade_id=trade_id,
            strategy=entry.strategy,
            net_pnl=net_pnl,
            gross_pnl=gross_pnl,
            fees=fee_cost,
            slippage=slippage_cost,
            holding_time_seconds=(datetime.now() - entry.entry_time).total_seconds(),
            pnl_percent=pnl_percent,
            include_in_kpi=include_in_kpi,
            reason=reason,
        )

    def calculate_unrealized_pnl(self, current_prices: Dict[str, float]) -> float:
        """
        Calculate total unrealized PnL for all active positions.
        Args:
            current_prices: Dict mapping token_id -> current market price
        """
        total_unrealized = 0.0
        
        for trade_id, entry in self.active_trades.items():
            current_price = current_prices.get(entry.token_id)
            
            if current_price is None:
                # If price unavailable, assume no change (0 unrealized)
                # logger.debug(f"Price missing for {entry.token_id}, skipping unrealized calc")
                continue
                
            shares = entry.shares if entry.shares > 0 else (entry.size / entry.entry_price if entry.entry_price > 0 else 0)
            
            if entry.side.upper() == "BUY":
                # Long: (Current - Entry) * Shares
                trade_pnl = (current_price - entry.entry_price) * shares
            else:
                # Short: (Entry - Current) * Shares
                trade_pnl = (entry.entry_price - current_price) * shares
                
            total_unrealized += trade_pnl
            
        return total_unrealized

    def add_thesis_challenge(self, trade_id: str, challenge_packet: Dict):
        """
        Attach a 'Challenge' or 'Anti-Thesis' to an active trade.
        Challenge Packet Structure:
        {
            "source": str,
            "reasoning": str,
            "severity": float (0.0 to 1.0),
            "timestamp": isoformat
        }
        """
        entry = self.active_trades.get(trade_id)
        if not entry:
            logger.warning(f"⚠️ Cannot challenge unknown trade: {trade_id}")
            return
            
        if "challenges" not in entry.metadata:
            entry.metadata["challenges"] = []
            
        entry.metadata["challenges"].append(challenge_packet)
        logger.info(f"🚩 [PnL] Thesis challenged for {trade_id} by {challenge_packet.get('source')}")

    def get_summary(self) -> Dict:
        return {
            "total_pnl": self.total_realized_pnl,
            "total_pnl_kpi": self.total_realized_pnl_kpi,
            "strategy_breakdown": self.strategy_pnl,
            "strategy_breakdown_kpi": self.strategy_pnl_kpi,
            "open_positions": len(self.active_trades),
            "closed_trades": len(self.history)
        }
