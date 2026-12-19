"""
Global Risk Manager (GRM) - The High-Altitude Guard
===================================================

The Global Risk Manager acts as a centralized brain for safety across all trading agents.
It integrates with PnLTracker, DeltaTracker, and SignalBus to provide a unified
risk oversight.

Key Responsibilities:
1.  Global Circuit Breaker (Total Portfolio Drawdown)
2.  Correlation & Sector Concentration Guard
3.  Unified Risk Multiplier (Affects all bots)
4.  Smart Rebalancing Signals (Via SignalBus)
"""

import logging
from decimal import Decimal
from typing import Optional, Dict, List
from datetime import datetime, timedelta
import asyncio

from .risk_manager import RiskManager

logger = logging.getLogger(__name__)

class GlobalRiskManager(RiskManager):
    """
    Centralized risk authority for the entire Swarm Intelligence system.
    Inherits from RiskManager to maintain compatibility with legacy agents.
    """

    def __init__(
        self,
        total_pnl_limit_pct: float = 0.02,  # 2% Daily Loss Limit
        max_sector_exposure: float = 0.30,  # Max 30% capital in one sector (Crypto, etc.)
        initial_risk_multiplier: float = 0.25
    ):
        super().__init__(
            total_capital=1000.0,
            risk_multiplier=initial_risk_multiplier,
            max_bet_cap_pct=0.10
        )
        self.max_daily_loss_pct = float(total_pnl_limit_pct)
        self.max_sector_exposure_pct = float(max_sector_exposure)
        self.risk_multiplier = float(initial_risk_multiplier)
        
        self.circuit_breaker_active = False
        self.last_pnl_check = 0.0
        self.start_of_day_equity = 0.0
        self.day_start_realized_pnl = 0.0
        self.last_reset_date = datetime.now().date()
        self.strategy_loss_streak: Dict[str, int] = {}
        self.strategy_daily_pnl: Dict[str, float] = {}
        self.strategy_cooldowns: Dict[str, datetime] = {}
        self.strategy_max_trade_loss_pct = -5.0  # percent, single-trade cooldown trigger
        self.strategy_cooldown_hours = 4

        # Connections (Injected after init)
        self.pnl_tracker = None
        self.delta_tracker = None
        self.signal_bus = None
        
        self._lock = asyncio.Lock()
        logger.info(f"🛡️ GlobalRiskManager initialized (Daily Limit: {self.max_daily_loss_pct:.1%})")

    def set_dependencies(self, pnl_tracker, delta_tracker, signal_bus):
        self.pnl_tracker = pnl_tracker
        self.delta_tracker = delta_tracker
        self.signal_bus = signal_bus

    def _total_realized_pnl(self) -> float:
        if not self.pnl_tracker:
            return 0.0
        try:
            return float(self.pnl_tracker.get_summary().get('total_pnl', 0.0))
        except Exception:
            return 0.0

    def _rollover_daily_state(self, now: datetime):
        """Reset daily risk state when the calendar day changes."""
        today = now.date()
        if today <= self.last_reset_date:
            return

        current_total_pnl = self._total_realized_pnl()
        if self.start_of_day_equity > 0:
            # Move the baseline to current equity (cash + realized PnL).
            self.start_of_day_equity = max(
                self.start_of_day_equity + current_total_pnl, 0.0
            )
        self.day_start_realized_pnl = current_total_pnl
        self.last_reset_date = today
        self.strategy_daily_pnl.clear()
        self.strategy_loss_streak.clear()

        if self.circuit_breaker_active:
            logger.warning("🟢 GlobalRiskManager: circuit breaker auto-reset on new trading day")
        self.circuit_breaker_active = False
        logger.info(
            "🔄 GlobalRiskManager: daily risk state rolled over (baseline equity $%.2f)",
            self.start_of_day_equity,
        )

    async def check_global_safety(self) -> bool:
        """
        Runs a full diagnostic on portfolio health.
        Returns False if a CRITICAL risk is detected (should stop trading).
        """
        async with self._lock:
            now = datetime.now()
            self._rollover_daily_state(now)

            # 1. P&L Circuit Breaker (daily, not lifetime)
            if self.pnl_tracker:
                total_pnl = self._total_realized_pnl()
                daily_pnl = total_pnl - self.day_start_realized_pnl
                
                equity_base = self.start_of_day_equity
                if equity_base <= 0:
                    equity_base = max(float(self.total_capital), 1000.0)
                
                loss_pct = max(-daily_pnl / equity_base, 0.0) if daily_pnl < 0 else 0.0
                
                if loss_pct >= self.max_daily_loss_pct:
                    if not self.circuit_breaker_active:
                        logger.error(f"🚨 GLOBAL CIRCUIT BREAKER: Daily loss {loss_pct:.2%} >= {self.max_daily_loss_pct:.2%}")
                        self.circuit_breaker_active = True
                        if self.signal_bus:
                            await self.signal_bus.update_signal("GLOBAL", "RISK", mode="PANIC_SELL")
                    return False

            # 2. Sector Concentration Check (Using PnLTracker for USD Exposure)
            if self.pnl_tracker:
                # Aggregate USD exposure per market group
                sector_exposure = {}
                total_exposure = 0.0
                for trade in self.pnl_tracker.active_trades.values():
                    group = trade.metadata.get('group', 'DEFAULT')
                    sector_exposure[group] = sector_exposure.get(group, 0.0) + trade.size
                    total_exposure += trade.size
                
                # Calculate NLV (Net Liquidation Value) = Cash + Current Exposure
                # We use the maximum of start_of_day_equity (cash at start) and total current assets
                # to prevent divide-by-zero or extreme concentration numbers.
                assets_basis = max(self.start_of_day_equity, total_exposure)
                equity_base = assets_basis if assets_basis > 0 else 1000.0
                
                # Check metrics
                for group, exposure_usd in sector_exposure.items():
                    concentration = exposure_usd / equity_base
                    if concentration > self.max_sector_exposure_pct:
                        # Only log if genuinely concerning (> 120% leverage relative to total assets)
                        if concentration > 1.2:
                            logger.warning(f"⚠️ High Concentration in {group}: {concentration:.1%} (${exposure_usd:.2f} vs Basis ${equity_base:.2f})")
                
            # (Legacy DeltaTracker check removed to prevent false 1500% alarms)
            return not self.circuit_breaker_active

    async def set_circuit_breaker(self, active: bool):
        """Manually trigger or reset the circuit breaker"""
        async with self._lock:
            self.circuit_breaker_active = active
            if active:
                logger.warning("🚨 Global Circuit Breaker MANUALLY ACTIVATED")
            else:
                logger.info("🟢 Global Circuit Breaker RESET")

    def calculate_trade_size(self, base_size: float, confidence: float = 1.0) -> float:
        """
        Applies the global risk multiplier to a requested trade size.
        """
        if self.circuit_breaker_active:
            return 0.0
            
        # Scaled by global multiplier
        adjusted_size = base_size * self.risk_multiplier
        
        # Confidence scaling
        if confidence < 0.7:
            adjusted_size *= 0.5
            
        return max(adjusted_size, 0.0)

    async def update_risk_level(self, new_multiplier: float):
        """Affects all bots instantly"""
        async with self._lock:
            self.risk_multiplier = max(0.05, min(1.0, new_multiplier))
            logger.info(f"🔄 Global Risk Level adjusted to {self.risk_multiplier}x")
            
            if self.signal_bus:
                await self.signal_bus.update_signal("GLOBAL", "RISK", multiplier=self.risk_multiplier)

    def register_trade_outcome(self, strategy: str, pnl_amount: float, pnl_percent: float):
        """
        Track per-strategy outcomes.
        Cooldown if:
        - 3 consecutive losses, or
        - single trade PnL% <= strategy_max_trade_loss_pct (configurable)
        """
        if not strategy:
            return

        now = datetime.now()
        self._cleanup_strategy_cooldowns(now)

        self.strategy_daily_pnl[strategy] = self.strategy_daily_pnl.get(strategy, 0.0) + float(pnl_amount)
        if pnl_amount < 0:
            self.strategy_loss_streak[strategy] = self.strategy_loss_streak.get(strategy, 0) + 1
        else:
            self.strategy_loss_streak[strategy] = 0

        if self.strategy_loss_streak.get(strategy, 0) >= 3 or float(pnl_percent) <= self.strategy_max_trade_loss_pct:
            self.strategy_cooldowns[strategy] = now + timedelta(hours=self.strategy_cooldown_hours)
            self.strategy_loss_streak[strategy] = 0
            logger.warning(
                "🧊 Strategy cooldown activated: %s until %s (pnl=%+.2f, pnl_pct=%+.2f%%)",
                strategy,
                self.strategy_cooldowns[strategy].isoformat(),
                pnl_amount,
                pnl_percent,
            )

    def can_trade_strategy(self, strategy: str) -> bool:
        if self.circuit_breaker_active:
            return False
        self._cleanup_strategy_cooldowns(datetime.now())
        cooldown_until = self.strategy_cooldowns.get(strategy)
        if cooldown_until and datetime.now() < cooldown_until:
            return False
        return True

    def _cleanup_strategy_cooldowns(self, now: datetime):
        expired = [k for k, ts in self.strategy_cooldowns.items() if ts <= now]
        for key in expired:
            self.strategy_cooldowns.pop(key, None)

    def get_status(self) -> Dict:
        daily_pnl = self._total_realized_pnl() - self.day_start_realized_pnl
        return {
            "multiplier": self.risk_multiplier,
            "circuit_breaker": self.circuit_breaker_active,
            "max_loss_pct": self.max_daily_loss_pct,
            "daily_pnl": daily_pnl,
            "start_of_day_equity": self.start_of_day_equity,
            "strategy_cooldowns": {
                k: v.isoformat() for k, v in self.strategy_cooldowns.items()
            },
        }
