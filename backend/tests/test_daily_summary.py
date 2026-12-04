"""The daily summary counts the trades that closed that day, the same ones its P&L covers."""
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, patch

from app.bot.engine import Engine
from app.config import settings


def engine_target():
    return settings.bot_min_trades_per_day


class DailySummaryTests(unittest.TestCase):
    def test_counts_closed_trades_not_entries(self):
        tg = Mock(); tg.summary_text.return_value = "text"
        engine = Engine(tg=tg, clock=lambda: datetime(2026, 12, 5, 0, 0, 30, tzinfo=timezone.utc).timestamp())
        bot = Mock(user_id=7, last_summary_date="2026-12-04")
        stats = dict(closed=8, trades=5, wins=8, losses=0, pnl=307.74)
        with patch("app.bot.engine.statistics.period_stats", return_value=stats) as period, \
             patch("app.bot.engine.record") as record, patch.object(engine, "notify") as notify:
            engine.daily_summary(Mock(), bot)
        start, end = period.call_args.args[2:4]
        self.assertEqual((start.isoformat(), end.isoformat()), ("2026-12-04T00:00:00+00:00", "2026-12-05T00:00:00+00:00"))
        tg.summary_text.assert_called_once_with("2026-12-04", 8, 8, 0, 307.74, "Bybit", 5, engine_target())
        self.assertIn("8 closed trade(s), +307.74 USDT, 5 new entries", record.call_args.args[3])
        self.assertEqual(bot.last_summary_date, "2026-12-05")
        notify.assert_called_once()


if __name__ == "__main__":
    unittest.main()
