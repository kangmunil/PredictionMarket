import json
import os
from dotenv import load_dotenv

load_dotenv()

class Config:
    _dry_run_override = None
    _tg_alerts_override = None
    _tg_min_size_override = None
    
    def __init__(self):
        pass

    @property
    def HOST(self):
        return os.getenv("POLY_HOST", "https://clob.polymarket.com")

    @property
    def CHAIN_ID(self):
        return int(os.getenv("POLY_CHAIN_ID", 137))

    @property
    def SIGNATURE_TYPE(self):
        return int(os.getenv("POLY_SIGNATURE_TYPE", 1))

    @property
    def PRIVATE_KEY(self):
        return os.getenv("PRIVATE_KEY")

    @property
    def ARB_EXECUTOR_ADDRESS(self):
        return os.getenv("ARB_EXECUTOR_ADDRESS")

    @property
    def FUNDER_ADDRESS(self):
        return os.getenv("FUNDER_ADDRESS")
    
    @property
    def NEWS_API_KEY(self):
        return os.getenv("NEWS_API_KEY")

    @property
    def TREE_NEWS_API_KEY(self):
        return os.getenv("TREE_NEWS_API_KEY")
    
    @property
    def TARGET_WALLETS(self) -> list:
        """Returns a list of all active target wallets from env"""
        return [
            addr for addr in [
                os.getenv("TARGET_WALLET_1"),
                os.getenv("TARGET_WALLET_2"),
                os.getenv("TARGET_WALLET_3")
            ] if addr
        ]

    @property
    def MONITOR_KEYWORDS(self) -> list:
        """감시할 뉴스 키워드 리스트 ( .env에서 설정 가능 )"""
        kw_env = os.getenv("MONITOR_KEYWORDS")
        if kw_env:
            return [k.strip() for k in kw_env.split(",")]
        
        # 최적화된 메이저 코인 + 정책 키워드 (범위 확장)
        return [
            "bitcoin", "btc", "ethereum", "eth", "solana", "sol", "xrp", "doge",
            "trump", "elon musk", "fed rate", "powell", "inflation", 
            "sec", "crypto regulation", "binance", "coinbase",
            "hack", "listing", "liquidation"
        ]

    @property
    def IGNORED_MARKETS(self) -> list:
        """Blacklisted markets to avoid trading"""
        return [
            "Will bitcoin hit $1m before GTA VI?",
        ]

    @property
    def WS_URL(self):
        return "wss://ws-subscriptions-clob.polymarket.com"

    @property
    def RPC_URL(self):
        return os.getenv("POLYGON_RPC_URL", "https://polygon-bor-rpc.publicnode.com")

    @property
    def DRY_RUN(self) -> bool:
        """
        Master switch for trading execution.
        If True, no real transactions are sent.
        """
        if Config._dry_run_override is not None:
            return Config._dry_run_override
            
        val = os.getenv("DRY_RUN", "True").lower()
        return val in ("true", "1", "yes", "on")

    @DRY_RUN.setter
    def DRY_RUN(self, value: bool):
        Config._dry_run_override = bool(value)

    @property
    def BUDGET_MODE(self) -> str:
        return os.getenv("BUDGET_MODE", "simulation")

    @property
    def MAX_POSITION_SIZE(self) -> float:
        """Max USD size for a single position"""
        return float(os.getenv("MAX_POSITION_SIZE", "10.0"))

    @property
    def STATARB_BLOCK_SYNTHETIC_HISTORY(self) -> bool:
        """
        If True, StatArb will block new entries when either leg uses
        synthetic history instead of real market history.
        """
        val = os.getenv("STATARB_BLOCK_SYNTHETIC_HISTORY", "true").lower()
        return val in ("true", "1", "yes", "on")

    @property
    def STATARB_PROXY_MAX_EXPIRY_DIFF_HOURS(self) -> int:
        """Maximum expiry gap allowed when building proxy-peg pairs."""
        try:
            return max(1, int(os.getenv("STATARB_PROXY_MAX_EXPIRY_DIFF_HOURS", "12")))
        except (TypeError, ValueError):
            return 12

    @property
    def ENABLE_ELITE_MIMIC(self) -> bool:
        """Whether EliteMimic agent should be initialized."""
        val = os.getenv("ENABLE_ELITE_MIMIC", "true").lower()
        return val in ("true", "1", "yes", "on")

    @property
    def RISK_PER_TRADE_PERCENT(self) -> float:
        """Percentage of portfolio to risk per trade (0.01 = 1%)"""
        return float(os.getenv("RISK_PER_TRADE_PERCENT", "0.02"))

    @property
    def GLOBAL_DAILY_LOSS_LIMIT_PCT(self) -> float:
        """Global daily loss hard-stop percentage."""
        return float(os.getenv("GLOBAL_DAILY_LOSS_LIMIT_PCT", "0.02"))

    @property
    def STRATEGY_MAX_TRADE_LOSS_PCT(self) -> float:
        """Per-strategy single-trade loss threshold in percent (negative number)."""
        return float(os.getenv("STRATEGY_MAX_TRADE_LOSS_PCT", "-5.0"))

    @property
    def STRATEGY_COOLDOWN_HOURS(self) -> int:
        """Per-strategy cooldown duration after risk trigger."""
        return int(os.getenv("STRATEGY_COOLDOWN_HOURS", "4"))

    @property
    def CANCEL_UNFILLED_TAKER_ORDERS(self) -> bool:
        """If True, cancel the unfilled remainder of taker orders after fill verification."""
        val = os.getenv("CANCEL_UNFILLED_TAKER_ORDERS", "true").lower()
        return val in ("true", "1", "yes", "on")

    @property
    def TAKER_FEE(self) -> float:
        return float(os.getenv("TAKER_FEE", "0.002"))

    @property
    def DRY_RUN_SLIPPAGE_BPS(self) -> int:
        """Simulated slippage in basis points (1 = 0.01%)"""
        return int(os.getenv("DRY_RUN_SLIPPAGE_BPS", "20")) # 0.2%

    @property
    def DRY_RUN_FEE_BPS(self) -> int:
        """Simulated trading fee in basis points"""
        return int(os.getenv("DRY_RUN_FEE_BPS", "10")) # 0.1%

    @property
    def SLIPPAGE_BUFFER(self) -> float:
        return float(os.getenv("SLIPPAGE_BUFFER", "0.001"))  # 0.0015 -> 0.001 (0.1%)

    @property
    def DISABLE_SLIPPAGE_PROTECTION(self) -> bool:
        val = os.getenv("DISABLE_SLIPPAGE_PROTECTION", "false").lower()
        return val in ("true", "1", "yes", "on")

    @property
    def DELTA_LIMITS(self) -> dict:
        """
        Returns a dictionary of market-group delta limits.
        Structure:
        {
            "BTC_15M": {"hard": 2000.0, "soft": 1500.0},
            "ETH_15M": {"hard": 1500.0, "soft": 1100.0},
            "DEFAULT": {"hard": 800.0, "soft": 600.0},
        }
        """
        defaults = {
            "BTC_15M": {
                "hard": float(os.getenv("DELTA_LIMIT_BTC15M_HARD", "2000")),
                "soft": float(os.getenv("DELTA_LIMIT_BTC15M_SOFT", "1500")),
            },
            "ETH_15M": {
                "hard": float(os.getenv("DELTA_LIMIT_ETH15M_HARD", "1500")),
                "soft": float(os.getenv("DELTA_LIMIT_ETH15M_SOFT", "1100")),
            },
            "CRYPTO": {
                "hard": float(os.getenv("DELTA_LIMIT_CRYPTO_HARD", "1200")),
                "soft": float(os.getenv("DELTA_LIMIT_CRYPTO_SOFT", "900")),
            },
            "DEFAULT": {
                "hard": float(os.getenv("DELTA_LIMIT_DEFAULT_HARD", "800")),
                "soft": float(os.getenv("DELTA_LIMIT_DEFAULT_SOFT", "600")),
            },
        }

        overrides = os.getenv("DELTA_LIMITS_JSON")
        if overrides:
            try:
                parsed = json.loads(overrides)
                for key, value in parsed.items():
                    if isinstance(value, dict):
                        normalized_key = str(key).upper()
                        defaults[normalized_key] = {
                            "hard": float(value.get("hard"))
                            if value.get("hard") is not None
                            else None,
                            "soft": float(value.get("soft"))
                            if value.get("soft") is not None
                            else None,
                        }
            except json.JSONDecodeError:
                pass

        return defaults

    @property
    def SPREAD_REGIME_THRESHOLDS(self) -> dict:
        """
        Returns thresholds for classifying spread regimes.
        efficient: spreads below this are considered efficient (skip/size down)
        neutral: spreads below this (but above efficient) are neutral; above is inefficient
        """
        # Defaults expressed as ratios of mid-price (0.005 == 50 bps, 0.02 == 200 bps)
        efficient = float(os.getenv("SPREAD_EFFICIENT_MAX", "0.005"))
        neutral = float(os.getenv("SPREAD_NEUTRAL_MAX", "0.02"))
        if neutral <= efficient:
            neutral = efficient * 2.0
        return {"efficient": efficient, "neutral": neutral}

    @property
    def AI_MODEL_VALIDATOR(self) -> str:
        return os.getenv("AI_MODEL_VALIDATOR", "deepseek/deepseek-v3.2-speciale")

    @property
    def ENABLE_ENSEMBLE_VERIFICATION(self) -> bool:
        val = os.getenv("ENABLE_ENSEMBLE_VERIFICATION", "true").lower()
        return val in ("true", "1", "yes", "on")

    # --- Unified Token Management ---
    @property
    def GLOBAL_MONITOR_LIMIT(self) -> int:
        """Total number of tokens/markets to track in the system."""
        return int(os.getenv("GLOBAL_MONITOR_LIMIT", "2000"))

    @property
    def DISCOVERY_BATCH_SIZE(self) -> int:
        """Maximum number of markets to fetch in a single discovery scan batch."""
        return int(os.getenv("DISCOVERY_BATCH_SIZE", "500"))

    @property
    def STRATEGY_MARKET_CAP(self) -> int:
        """Maximum number of markets a single strategy agent should monitor."""
        return int(os.getenv("STRATEGY_MARKET_CAP", "1000"))

    # --- Telegram & Notifications ---
    @property
    def TELEGRAM_MIN_TRADE_SIZE(self) -> float:
        """Minimum trade size in USD to trigger a Telegram notification."""
        if Config._tg_min_size_override is not None:
            return Config._tg_min_size_override
        return float(os.getenv("TELEGRAM_MIN_TRADE_SIZE", "1.0"))

    @TELEGRAM_MIN_TRADE_SIZE.setter
    def TELEGRAM_MIN_TRADE_SIZE(self, value: float):
        Config._tg_min_size_override = float(value)

    @property
    def TELEGRAM_NOTIFICATIONS_ENABLED(self) -> bool:
        """Global toggle for Telegram trade notifications."""
        if Config._tg_alerts_override is not None:
            return Config._tg_alerts_override
        val = os.getenv("TELEGRAM_NOTIFICATIONS_ENABLED", "True").lower()
        return val in ("true", "1", "yes", "on")

    @TELEGRAM_NOTIFICATIONS_ENABLED.setter
    def TELEGRAM_NOTIFICATIONS_ENABLED(self, value: bool):
        Config._tg_alerts_override = bool(value)
