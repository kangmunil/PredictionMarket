import os

from src.core.config import Config


def test_monitor_keywords_default_is_not_concatenated():
    Config.MONITOR_KEYWORDS  # no-op for attribute access
    old = os.environ.get("MONITOR_KEYWORDS")
    try:
        os.environ.pop("MONITOR_KEYWORDS", None)
        config = Config()

        assert "liquidationhack" not in config.MONITOR_KEYWORDS
        assert "liquidation" in config.MONITOR_KEYWORDS
        assert config.MONITOR_KEYWORDS.count("liquidation") == 1
    finally:
        if old is not None:
            os.environ["MONITOR_KEYWORDS"] = old
