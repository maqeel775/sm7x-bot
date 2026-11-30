"""BOT_MAIN_ENABLED=false stops new main-strategy entries but keeps managing open trades."""
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from app.bot.engine import Engine
from app.config import settings


class MainPauseTests(unittest.TestCase):
    def run_cycle(self, enabled, venue="WEEX", paused="", trend=False):
        bot = SimpleNamespace(id=1, user_id=1, status="running")
        db = MagicMock()
        db.scalars.return_value.all.return_value = [bot]
        engine = Engine(client=Mock(), tg=Mock(), clock=lambda: 1_795_600_000.0,
                        session_factory=Mock(return_value=db), venue_name=venue)
        db.__enter__.return_value = db
        engine.end_if_plan_expired = Mock()
        engine.manage = Mock()
        engine.scan = Mock(return_value=[])
        engine.open_trades = Mock()
        engine.daily_summary = Mock()
        engine.retry_settlement = Mock()
        engine.trend_cycle = Mock()
        with patch.object(settings, "bot_main_enabled", enabled), patch.object(settings, "bot_trend_enabled", trend), \
                patch.object(settings, "bot_main_paused_exchanges", paused):
            engine.cycle()
        return engine

    def test_paused_main_strategy_does_not_scan_but_still_manages(self):
        engine = self.run_cycle(False)
        engine.scan.assert_not_called()
        engine.open_trades.assert_not_called()
        engine.manage.assert_called_once()

    def test_enabled_main_strategy_scans(self):
        engine = self.run_cycle(True)
        engine.scan.assert_called_once()
        engine.manage.assert_called_once()

    def test_pause_on_one_exchange_keeps_its_trend_and_other_exchanges(self):
        weex = self.run_cycle(True, "WEEX", " weex, ", trend=True)
        weex.scan.assert_not_called()
        weex.open_trades.assert_not_called()
        weex.manage.assert_called_once()
        weex.trend_cycle.assert_called_once()
        for venue in ("Bybit", "BingX"):
            self.run_cycle(True, venue, "WEEX").scan.assert_called_once()


if __name__ == "__main__":
    unittest.main()
