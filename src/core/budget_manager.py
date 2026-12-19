"""
Global Budget Manager - Memory-based Wallet Coordination
========================================================

Prevents race conditions when multiple agents share a single capital pool.
Optimized for Swarm System (Single Process).

Architecture:
- In-memory state (asyncio.Lock)
- Strategy-based allocation (40% ArbHunter, 35% StatArb, 25% EliteMimic)
- Reserve buffer (10%) for high-priority opportunities

Author: ArbHunter V2.0 Upgrade (Swarm Edition)
Created: 2026-01-06
"""

import asyncio
import time
import logging
from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple, Union
from decimal import Decimal
import os

logger = logging.getLogger(__name__)

@dataclass
class AllocationDecision:
    approved: bool
    allocation_id: Optional[str] = None
    strategy: str = ""
    amount: Decimal = field(default_factory=lambda: Decimal("0"))
    tier: str = "TIER_1"
    cap_remaining: Decimal = field(default_factory=lambda: Decimal("0"))
    available: Decimal = field(default_factory=lambda: Decimal("0"))
    reason: str = ""

    def __bool__(self) -> bool:  # Allows `if decision:`
        return self.approved


class BudgetManager:
    """
    Centralized budget coordinator using In-Memory locking.
    Optimized for 'Unified Sniper Pool' mode.
    All strategies share a single capital pool.
    """

    def __init__(self, total_capital: float = 1000.0):
        # State
        self.total_capital = Decimal(str(total_capital))
        # Allocations: ID -> (Amount, Strategy)
        self.allocations: Dict[str, Tuple[Decimal, str]] = {} 
        self.locked_funds = Decimal("0") # Total currently allocated
        self._lock = asyncio.Lock()
        # Strategy Weights (Task 11: Multi-Strategy Weighting)
        # Default allocation caps
        self.strategy_weights = {
            "arbhunter": Decimal("0.30"),
            "statarb": Decimal("0.25"),
            "news_scalper": Decimal("0.20"),
            "trend_follower": Decimal("0.15"),
            "spread_scalper": Decimal("0.10"),
        }
        
        # Load min order value
        self.min_order_value = Decimal(str(os.getenv("MIN_ORDER_VALUE_USD", "1.0")))
        self.entry_blocked_until = None
        self.entry_block_reason = ""
        
        logger.info(f"💰 BudgetManager initialized with Unified Pool: ${self.total_capital:.2f}")
        logger.info(
            "⚖️  Weights: Arb=%s StatArb=%s News=%s Trend=%s Spread=%s",
            f"{self.strategy_weights['arbhunter']:.0%}",
            f"{self.strategy_weights['statarb']:.0%}",
            f"{self.strategy_weights['news_scalper']:.0%}",
            f"{self.strategy_weights['trend_follower']:.0%}",
            f"{self.strategy_weights['spread_scalper']:.0%}",
        )

    @property
    def is_low_capital(self) -> bool:
        """Check if available capital is below minimum order size"""
        return (self.total_capital - self.locked_funds) < self.min_order_value

    @property
    def is_entry_blocked(self) -> bool:
        if self.entry_blocked_until is None:
            return False
        from datetime import datetime
        if datetime.now() >= self.entry_blocked_until:
            self.entry_blocked_until = None
            self.entry_block_reason = ""
            return False
        return True

    def set_entry_block(self, reason: str, minutes: int = 15):
        from datetime import datetime, timedelta
        self.entry_blocked_until = datetime.now() + timedelta(minutes=max(1, minutes))
        self.entry_block_reason = reason
        logger.warning(
            "⛔ Entry allocations blocked for %sm due to %s",
            minutes,
            reason,
        )

    async def sync_with_real_pnl(self, realized_pnl: float, base_equity: float):
        """
        Synchronize total capital based on actual realized PnL.
        Total Capital = Base Equity + Realized PnL
        """
        async with self._lock:
            old_capital = self.total_capital
            self.total_capital = Decimal(str(base_equity)) + Decimal(str(realized_pnl))
            
            if self.total_capital != old_capital:
                logger.info(f"🔄 Budget Sync: ${old_capital:.2f} -> ${self.total_capital:.2f} (PnL: ${realized_pnl:+.2f})")

    async def connect(self):
        """Mock method for compatibility"""
        pass

    async def request_allocation(
        self,
        strategy: str,
        amount: Decimal,
        priority: str = "normal",
        confidence: float = 1.0 
    ) -> AllocationDecision:
        """
        Request capital allocation from the shared pool.
        """
        async with self._lock:
            amount = Decimal(str(amount))
            if self.is_entry_blocked:
                return AllocationDecision(
                    approved=False,
                    strategy=strategy,
                    amount=amount,
                    reason=f"entry_blocked:{self.entry_block_reason or 'degraded_mode'}",
                )
            # Re-calculate available liquid funds
            # Available = Total - Locked
            available_funds = self.total_capital - self.locked_funds
            
            # 1. Sanity Check
            if available_funds < 0:
                available_funds = Decimal("0")

            # Tiered Allocation & Strategy Caps
            # TIER 1: Structural Strategies (High Limits)
            # TIER 2: Predictive Strategies (Strict Micro-Limits)
            
            # Default to TIER 2 (Safe by default)
            tier = "TIER_2" if strategy in {"news_scalper", "statarb", "elitemimic"} else "TIER_1"
            
            # Tier Limits
            if tier == "TIER_2":
                MICRO_CAP = Decimal("25.0")
                if amount > MICRO_CAP:
                    logger.warning(f"🛑 [Tier 2 Restriction] {strategy} requested ${amount:.2f} > ${MICRO_CAP:.2f} limit. Denied.")
                    return AllocationDecision(
                        approved=False,
                        strategy=strategy,
                        amount=amount,
                        tier=tier,
                        available=available_funds,
                        reason="tier_micro_cap",
                    )
            
            # Weighted Cap Check (Task 11) for TIER 1
            strategy_weight = self.strategy_weights.get(strategy, Decimal("1.0"))
            strategy_cap = self.total_capital * strategy_weight
            current_usage = sum(amt for amt, s in self.allocations.values() if s == strategy)
            cap_remaining = max(strategy_cap - current_usage, Decimal("0"))

            # 3. Check Affordability
            if amount > available_funds:
                logger.warning(f"❌ Allocation Denied ({strategy}): Requested ${amount:.2f} > Avail ${available_funds:.2f}")
                return AllocationDecision(
                    approved=False,
                    strategy=strategy,
                    amount=amount,
                    tier=tier,
                    cap_remaining=cap_remaining,
                    available=available_funds,
                    reason="insufficient_funds",
                )

            if current_usage + amount > strategy_cap and priority != "high":
                logger.warning(f"⚠️  {strategy} cap reached (${strategy_cap:.2f}). Denying normal priority request.")
                return AllocationDecision(
                    approved=False,
                    strategy=strategy,
                    amount=amount,
                    tier=tier,
                    cap_remaining=cap_remaining,
                    available=available_funds,
                    reason="strategy_cap",
                )

            # 3. Approve
            self.locked_funds += amount
            
            allocation_id = f"{strategy}:{time.time()}"
            # Store tuple (Amount, Owner) for validation
            self.allocations[allocation_id] = (amount, strategy)
            
            logger.info(f"✅ Allocation Approved ({strategy}): ${amount:.2f} | Remaining Pool: ${available_funds - amount:.2f}")
            return AllocationDecision(
                approved=True,
                allocation_id=allocation_id,
                strategy=strategy,
                amount=amount,
                tier=tier,
                cap_remaining=max(strategy_cap - (current_usage + amount), Decimal("0")),
                available=max(available_funds - amount, Decimal("0")),
                reason="approved",
            )

    async def release_allocation(
        self,
        strategy: str,
        allocation_id: Union[str, AllocationDecision, None],
        actual_spent: Decimal
    ):
        """
        Return unused funds to the pool.
        Includes security check to ensure strategy owns the allocation.
        """
        async with self._lock:
            actual_spent = Decimal(str(actual_spent))
            if isinstance(allocation_id, AllocationDecision):
                allocation_id = allocation_id.allocation_id
            if not allocation_id:
                return
            if allocation_id not in self.allocations:
                logger.debug(f"⚠️ Release ignored: Allocation {allocation_id} not found.")
                return

            allocated_amount, owner_strategy = self.allocations[allocation_id]
            
            # Security Check: Prevent Strategy A from releasing Strategy B's lock
            if owner_strategy != strategy:
                logger.error(f"🚨 Security Violation: {strategy} tried to release {owner_strategy}'s allocation {allocation_id}!")
                return

            # Clean up
            del self.allocations[allocation_id]
            
            self.locked_funds -= allocated_amount
            
            # Safety clamp
            if self.locked_funds < 0:
                self.locked_funds = Decimal("0")

            logger.info(f"🔓 Released Allocation {allocation_id} (Orig: ${allocated_amount:.2f}, Spent: ${actual_spent:.2f})")

    async def get_balances(self) -> Dict[str, Decimal]:
        """
        Get logical balances.
        For Unified mode, we report the same 'Available' for all strategies
        to indicate they have access to the pool.
        """
        async with self._lock:
            available = max(self.total_capital - self.locked_funds, Decimal("0"))
            balances = {
                "unified": available,
                "reserve": available,
            }
            for strategy in self.strategy_weights.keys():
                balances[strategy] = available
            # Backward-compat aliases
            balances.setdefault("arbhunter", available)
            balances.setdefault("statarb", available)
            balances.setdefault("elitemimic", available)
            balances.setdefault("news_scalper", available)
            balances.setdefault("trend_follower", available)
            balances.setdefault("spread_scalper", available)
            return balances

    async def get_status(self) -> dict:
        async with self._lock:
            available = max(self.total_capital - self.locked_funds, Decimal("0"))
            strategy_balances = {k: float(available) for k in self.strategy_weights.keys()}
            strategy_balances.setdefault("elitemimic", float(available))
            strategy_balances.setdefault("news_scalper", float(available))
            strategy_balances.setdefault("trend_follower", float(available))
            strategy_balances.setdefault("spread_scalper", float(available))
            strategy_balances["unified_pool"] = float(available)
            strategy_balances["reserve"] = float(available)
            return {
                "total_capital": float(self.total_capital),
                "locked": float(self.locked_funds),
                "available": float(available),
                "reserve": float(available),
                "balances": strategy_balances,
                "weights": {k: float(v) for k, v in self.strategy_weights.items()},
            }

    def update_total_capital(self, new_total: float):
        """Called by orchestrator to sync with real wallet balance"""
        self.total_capital = Decimal(str(new_total))

    async def rebalance_weights(self, strategy_perf: Dict[str, Dict[str, float]]):
        """
        Weekly rebalancing rule:
        PF >= 1.3 => +5%p, PF < 1.0 => -5%p, clamp 10%~40%.
        """
        async with self._lock:
            for strategy, perf in strategy_perf.items():
                if strategy not in self.strategy_weights:
                    continue
                pf = float(perf.get("profit_factor", 1.0))
                current = float(self.strategy_weights[strategy])
                if pf >= 1.3:
                    current += 0.05
                elif pf < 1.0:
                    current -= 0.05
                current = max(0.10, min(0.40, current))
                self.strategy_weights[strategy] = Decimal(str(round(current, 4)))
