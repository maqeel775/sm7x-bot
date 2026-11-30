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


class HeartbeatAndRecoveryTests(unittest.TestCase):
    """With main off, the worker still marks each 3-minute candle so the dashboard does not show
    'Status updates are delayed'; a one-off exchange error clears once positions read fine again."""

    def engine(self, bot, clock=1_795_600_000.0):
        db = MagicMock()
        db.scalars.return_value.all.return_value = [bot]
        db.__enter__.return_value = db
        db.get.return_value = bot
        engine = Engine(client=Mock(), tg=Mock(), clock=lambda: clock, session_factory=Mock(return_value=db),
                        venue_name="WEEX")
        for name in ("end_if_plan_expired", "manage", "open_trades", "daily_summary", "retry_settlement", "trend_cycle"):
            setattr(engine, name, Mock())
        engine.scan = Mock(return_value=[])
        return engine, db

    def kinds(self, db):
        return [c.args[0].kind for c in db.add.call_args_list if hasattr(c.args[0], "kind")]

    def test_heartbeat_once_per_candle_while_main_is_off(self):
        bot = SimpleNamespace(id=1, user_id=1, status="running", last_error=None, last_error_at=None)
        engine, db = self.engine(bot)
        with patch.object(settings, "bot_main_enabled", False):
            engine.cycle()
            engine.cycle()
        self.assertEqual(self.kinds(db).count("heartbeat"), 1)
        engine.scan.assert_not_called()
        with patch.object(settings, "bot_main_enabled", True):
            engine2, db2 = self.engine(bot)
            engine2.cycle()
        self.assertNotIn("heartbeat", self.kinds(db2))

    def test_old_error_clears_after_positions_read_fine(self):
        from datetime import datetime, timedelta, timezone
        now = datetime.fromtimestamp(1_795_600_000.0, timezone.utc)
        for age, cleared in ((timedelta(minutes=10), True), (timedelta(minutes=1), False)):
            bot = SimpleNamespace(id=1, user_id=1, status="running", last_error="WEEX did not return a valid response.",
                                  last_error_at=(now - age).replace(tzinfo=None))
            engine, _ = self.engine(bot)
            with patch.object(settings, "bot_main_enabled", False):
                engine.cycle()
            self.assertEqual(bot.last_error is None, cleared, age)

    def test_error_stays_while_positions_cannot_be_read(self):
        from datetime import datetime, timedelta, timezone
        from app.exchanges import ExchangeError
        now = datetime.fromtimestamp(1_795_600_000.0, timezone.utc)
        bot = SimpleNamespace(id=1, user_id=1, status="running", last_error="old", last_error_at=now - timedelta(hours=1))
        engine, _ = self.engine(bot)
        engine.manage = Mock(side_effect=ExchangeError("WEEX did not return a valid response."))
        with patch.object(settings, "bot_main_enabled", False):
            engine.cycle()
        self.assertEqual(bot.last_error, "WEEX did not return a valid response.")


if __name__ == "__main__":
    unittest.main()
