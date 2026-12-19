import asyncio
import json
import logging
import os
from datetime import datetime, timedelta
from decimal import Decimal

from src.core.rag_system_openrouter import OpenRouterRAGSystem, NewsEvent

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


async def run_backtest(lookback_days: int = 7, limit: int = 200) -> str:
    """
    Replay historical news from Supabase through the OpenRouter RAG model.
    Returns output json path.
    """
    openrouter_key = os.getenv("OPENROUTER_API_KEY")
    supabase_url = os.getenv("SUPABASE_URL")
    supabase_key = os.getenv("SUPABASE_KEY")

    if not (openrouter_key and supabase_url and supabase_key):
        raise RuntimeError("Missing OPENROUTER_API_KEY/SUPABASE_URL/SUPABASE_KEY")

    rag = OpenRouterRAGSystem(
        openrouter_api_key=openrouter_key,
        supabase_url=supabase_url,
        supabase_key=supabase_key,
    )

    logger.info("🚀 Starting news backtest for last %s days", lookback_days)

    try:
        from_date = (datetime.now() - timedelta(days=lookback_days)).isoformat()
        response = (
            rag.supabase.table("news_events")
            .select("*")
            .gt("published_at", from_date)
            .order("published_at", desc=True)
            .limit(limit)
            .execute()
        )
        events_data = response.data or []
        logger.info("📅 Loaded %s events", len(events_data))

        results = []
        counters = {"buy": 0, "sell": 0, "hold": 0}

        for item in events_data:
            published_at = item.get("published_at")
            if isinstance(published_at, str):
                published_dt = datetime.fromisoformat(published_at.replace("Z", "+00:00"))
            else:
                published_dt = datetime.now()

            event = NewsEvent(
                event_id=str(item.get("event_id") or "unknown"),
                title=str(item.get("title") or ""),
                content=str(item.get("content") or ""),
                source=str(item.get("source") or "unknown"),
                published_at=published_dt,
                entities=item.get("entities") or [],
                category=str(item.get("category") or "uncategorized"),
                url=item.get("url"),
                sentiment=item.get("sentiment"),
            )

            market_question = f"Will market sentiment move after: {event.title[:80]}?"
            impact = await rag.analyze_market_impact(
                event=event,
                market_id="backtest_news",
                current_price=Decimal("0.5"),
                market_question=market_question,
            )

            reco = str(impact.trade_recommendation or "hold").lower()
            if reco not in counters:
                reco = "hold"
            counters[reco] += 1

            results.append(
                {
                    "event_id": event.event_id,
                    "title": event.title,
                    "published_at": event.published_at.isoformat(),
                    "category": event.category,
                    "confidence": float(impact.confidence),
                    "recommendation": reco,
                    "suggested_price": float(impact.suggested_price),
                    "reasoning": impact.reasoning,
                }
            )

        avg_conf = sum(r["confidence"] for r in results) / len(results) if results else 0.0
        output = {
            "generated_at": datetime.now().isoformat(),
            "lookback_days": lookback_days,
            "count": len(results),
            "avg_confidence": avg_conf,
            "distribution": counters,
            "results": results,
        }

        os.makedirs("data/backtest_results", exist_ok=True)
        output_file = f"data/backtest_results/news_backtest_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        with open(output_file, "w", encoding="utf-8") as f:
            json.dump(output, f, ensure_ascii=False, indent=2)

        logger.info("✅ News backtest complete: %s", output_file)
        return output_file
    finally:
        await rag.close()


if __name__ == "__main__":
    asyncio.run(run_backtest())
