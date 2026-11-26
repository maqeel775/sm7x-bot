import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.bot.engine import Engine
from app.bot.strategy import Signal
from app.config import settings

NOW = datetime(2026, 11, 26, 6, 0, tzinfo=timezone.utc)


def stopped(symbol, minutes_ago, strategy=None):
    signal = {"strategy": strategy} if strategy else {}
    return SimpleNamespace(symbol=symbol, closed_at=NOW - timedelta(minutes=minutes_ago), signal=signal,
                           exit_reason="stop_loss")


class StopCooldownTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.open_positions.return_value = []
        self.client.trading_balance.return_value = (1000, 1000)
        self.engine = Engine(client=self.client, tg=Mock(), clock=lambda: NOW.timestamp(), venue_name="Bybit")
        self.bot = SimpleNamespace(user_id=7, status="running", last_error=None, last_error_at=None)
        self.db = Mock()
        self.stops = []
        self.db.scalars.side_effect = lambda query: Mock(all=Mock(
            return_value=self.stops if "bot_trades.exit_reason =" in str(query) else []))
        self.patches = [patch.object(self.engine, "keys", return_value=(None, "", "")),
                        patch.object(self.engine, "site", return_value="demo trading"),
                        patch.object(settings, "bot_max_positions", 3),
                        patch.object(settings, "bot_margin_mode", "isolated"),
                        patch.object(settings, "bot_stop_cooldown_minutes", 120)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def signal(self, symbol="INITUSDT"):
        return Signal(symbol, "Sell", 0.5, 0.001, 5.3, 0.49, 6532388, 0)

    def reasons(self):
        return [c.args[0].data["reason"] for c in self.db.add.call_args_list]

    def test_coin_is_paused_for_two_hours_after_its_stop_loss(self):
        self.stops = [stopped("INITUSDT", 30)]
        with patch.object(self.engine, "open_one", return_value=None) as place:
            self.engine.open_trades(self.db, self.bot, [self.signal(), self.signal("ENSOUSDT")])
        self.assertEqual([c.args[5].symbol for c in place.call_args_list], ["ENSOUSDT"])
        self.assertEqual(self.reasons(), ["stop_cooldown"])
        self.assertIn("07:30 UTC", self.db.add.call_args.args[0].message)

    def test_coin_trades_again_once_two_hours_passed(self):
        self.stops = [stopped("INITUSDT", 121)]
        with patch.object(self.engine, "open_one", return_value=None) as place:
            self.engine.open_trades(self.db, self.bot, [self.signal()])
        self.assertEqual(place.call_count, 1)

    def test_trend_stops_do_not_pause_the_main_strategy(self):
        self.stops = [stopped("INITUSDT", 10, "trend_supertrend_4h")]
        with patch.object(self.engine, "open_one", return_value=None) as place:
            self.engine.open_trades(self.db, self.bot, [self.signal()])
        self.assertEqual(place.call_count, 1)

    def test_zero_minutes_turns_the_pause_off(self):
        self.stops = [stopped("INITUSDT", 10)]
        with patch.object(settings, "bot_stop_cooldown_minutes", 0), \
             patch.object(self.engine, "open_one", return_value=None) as place:
            self.engine.open_trades(self.db, self.bot, [self.signal()])
        self.assertEqual(place.call_count, 1)


if __name__ == "__main__":
    unittest.main()
