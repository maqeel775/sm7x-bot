import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.bot.engine import Engine
from app.bot.strategy import Signal
from app.config import settings
from app.exchanges import ExchangeError
from app.exchanges.bingx import BingX
from app.exchanges.demo import safe_reason
from app.exchanges.weex import Weex

NOW = datetime(2026, 11, 24, 15, 0, tzinfo=timezone.utc)


class RejectCooldownTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.open_positions.return_value = []
        self.client.trading_balance.return_value = (1000, 1000)
        self.engine = Engine(client=self.client, tg=Mock(), clock=lambda: NOW.timestamp(), venue_name="BingX")
        self.bot = SimpleNamespace(user_id=7, status="running", last_error=None, last_error_at=None)
        self.db = Mock()
        self.db.scalars.return_value.all.return_value = []
        self.patches = [patch.object(self.engine, "keys", return_value=(None, "", "")),
                        patch.object(self.engine, "site", return_value="demo trading"),
                        patch.object(settings, "bot_max_positions", 2),
                        patch.object(settings, "bot_margin_mode", "isolated"),
                        patch.object(settings, "bot_reject_cooldown_minutes", 60)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def signal(self, symbol="LABUSDT"):
        return Signal(symbol, "Sell", 0.03035, 5e-05, 5.3, 0.02983, 6532388, 0)

    def later(self, minutes):
        self.engine.clock = lambda: (NOW + timedelta(minutes=minutes)).timestamp()

    def kinds(self):
        return [(c.args[0].kind, c.args[0].data["reason"]) for c in self.db.add.call_args_list]

    def test_rejected_symbol_is_paused_for_the_account_then_retried(self):
        with patch.object(self.engine, "open_one", side_effect=ExchangeError("BingX rejected the request (code 101209).")) as place:
            self.engine.open_trades(self.db, self.bot, [self.signal()])
            self.later(30)
            self.engine.open_trades(self.db, self.bot, [self.signal()])
            self.assertEqual(place.call_count, 1)
            self.assertEqual(self.kinds(), [("order_failed", "exchange_error"), ("signal_skipped", "recently_rejected")])
            self.assertIn("16:00 UTC", self.db.add.call_args.args[0].message)
            self.later(61)
            self.engine.open_trades(self.db, self.bot, [self.signal()])
            self.assertEqual(place.call_count, 2)

    def test_other_symbols_and_accounts_are_not_paused(self):
        with patch.object(self.engine, "open_one", side_effect=ExchangeError("rejected")) as place:
            self.engine.open_trades(self.db, self.bot, [self.signal()])
            self.engine.open_trades(self.db, self.bot, [self.signal("BTCUSDT")])
            other = SimpleNamespace(user_id=8, status="running", last_error=None, last_error_at=None)
            self.engine.open_trades(self.db, other, [self.signal()])
            self.assertEqual(place.call_count, 3)

    def test_network_failures_are_not_paused(self):
        with patch.object(self.engine, "open_one", side_effect=ExchangeError("BingX did not return a valid response.", 502)) as place:
            self.engine.open_trades(self.db, self.bot, [self.signal()])
            self.engine.open_trades(self.db, self.bot, [self.signal()])
            self.assertEqual(place.call_count, 2)

    def test_cooldown_zero_retries_every_signal(self):
        with patch.object(settings, "bot_reject_cooldown_minutes", 0), \
             patch.object(self.engine, "open_one", side_effect=ExchangeError("rejected")) as place:
            self.engine.open_trades(self.db, self.bot, [self.signal()])
            self.engine.open_trades(self.db, self.bot, [self.signal()])
            self.assertEqual(place.call_count, 2)


class ExchangeReasonTests(unittest.TestCase):
    def test_reason_is_kept_but_credential_like_text_is_removed(self):
        self.assertEqual(safe_reason("The position value exceeds the limit for this leverage."),
                         "The position value exceeds the limit for this leverage")
        cleaned = safe_reason("bad sign 3f9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c for https://x.test/a?apiKey=1")
        self.assertNotIn("3f9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c", cleaned)
        self.assertNotIn("https://", cleaned)
        self.assertEqual(safe_reason(None), "")
        self.assertLessEqual(len(safe_reason("x " * 500)), 160)

    @patch("app.exchanges.bingx.request_json")
    def test_bingx_error_includes_its_reason(self, transport):
        transport.return_value = {"code": 101209, "msg": "The maximum position value for this leverage is 5000 USDT"}
        with self.assertRaises(ExchangeError) as raised:
            BingX().call("swap/v2/quote/contracts")
        self.assertEqual(raised.exception.message,
                         "BingX rejected the request (code 101209): The maximum position value for this leverage is 5000 USDT.")
        self.assertEqual(raised.exception.code, 101209)

    @patch("app.exchanges.bingx.request_json")
    def test_bingx_error_without_reason_keeps_old_text(self, transport):
        transport.return_value = {"code": 101209}
        with self.assertRaises(ExchangeError) as raised:
            BingX().call("swap/v2/quote/contracts")
        self.assertEqual(raised.exception.message, "BingX rejected the request (code 101209).")

    @patch("app.exchanges.weex.request_json")
    def test_cancel_racing_a_fill_allows_status_reconciliation(self, transport):
        import json
        auth = ("demo", json.dumps(["secret", "passphrase"]))
        transport.return_value = {"success": False, "errorCode": "FAILED_ORDER_FILLED"}
        Weex().cancel_order(*auth, "BTCUSDT", "1")
        transport.return_value = {"success": False, "errorCode": "OTHER"}
        with self.assertRaises(ExchangeError):
            Weex().cancel_order(*auth, "BTCUSDT", "1")

    @patch("app.exchanges.weex.request_json")
    def test_weex_error_includes_its_reason(self, transport):
        transport.return_value = {"code": "40015", "msg": "Insufficient balance"}
        with self.assertRaises(ExchangeError) as raised:
            Weex().call("market/exchangeInfo")
        self.assertEqual(raised.exception.message, "WEEX rejected the request (40015): Insufficient balance.")


if __name__ == "__main__":
    unittest.main()
