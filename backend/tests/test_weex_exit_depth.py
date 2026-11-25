import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.bot.engine import Engine
from app.bot.strategy import Signal
from app.config import settings
from app.exchanges import ExchangeError
from app.exchanges.weex import Weex

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=timezone.utc)
RULES = {'T': dict(max_leverage=5, max_market_qty=1000, qty_step=.001, min_qty=.001, min_notional=5, tick=.01)}


class WeexExitDepthGateTests(unittest.TestCase):
    """WEEX Demo closes trailing exits with a worker market order, so a thin exit-side
    book must block the entry the same way it does on BingX."""

    def setUp(self):
        self.client = Mock()
        self.client._site.return_value = "demo trading"
        self.client.taker_fee_rate.return_value = .0006
        self.client.open_limit.return_value = 'limit-order'
        self.engine = Engine(client=self.client, venue_name="WEEX", tg=Mock(), clock=lambda: NOW.timestamp())
        self.engine.instrument_rules = RULES
        self.bot = SimpleNamespace(user_id=9, status='running')
        self.patches = [patch.object(settings, 'bot_exit_policy', 'risk_reward_v1'),
                        patch.object(settings, 'bot_entry_order', 'limit'),
                        patch.object(settings, 'bot_candle_minutes', 3)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def book(self, bids):
        now = self.engine.now_ms()
        return dict(bid=99.9, ask=100.1, exchange_ms=now, received_ms=now,
                    depth={"mark": dict(price=100, observed_ms=now), "bids": bids, "asks": [[100.1, 1000]]})

    def place(self):
        signal = Signal('T', 'Buy', 100, .5, 55, 95, 10000, 0, 99, 110)
        return self.engine.open_one(Mock(), self.bot, SimpleNamespace(exchange_name='WEEX'), '', '', signal, 250, 2.5)

    def test_thin_exit_book_blocks_entry(self):
        self.client.entry_quote.return_value = self.book([[99.9, .001], [95., 1000]])
        self.assertIsNone(self.place())
        self.client.entry_quote.assert_called_once_with("T", with_depth=True)
        self.client.open_limit.assert_not_called()

    def test_missing_depth_blocks_entry(self):
        self.client.entry_quote.side_effect = ExchangeError("depth unavailable")
        self.assertIsNone(self.place())
        self.client.open_limit.assert_not_called()

    def test_deep_book_keeps_entry_and_records_check(self):
        self.client.entry_quote.return_value = self.book([[99.9, 1000]])
        trade = self.place()
        self.assertIsNotNone(trade)
        self.assertEqual(trade.signal["paper_entry"]["exit_depth"]["action"], "keep")
        self.client.open_limit.assert_called_once()
        self.client.prepare_leverage.assert_not_called()  # BingX-only capacity calls stay BingX-only

    def test_bybit_is_not_gated(self):
        self.engine.venue_name = "Bybit"
        with patch('app.exchanges.bybit._site', return_value='demo trading'):
            self.client.entry_quote.return_value = {'bid': 99.9, 'ask': 100.1}
            self.assertIsNotNone(self.place())
        for call in self.client.entry_quote.call_args_list:
            self.assertNotIn("with_depth", call.kwargs)


class WeexDepthQuoteTests(unittest.TestCase):
    def test_parses_book_and_mark(self):
        client = Weex()
        replies = {"market/premiumIndex": [{"symbol": "RAVEUSDT", "markPrice": "0.1100"}],
                   "market/depth": {"bids": [["0.1099", "120"], ["0.1090", "50"]],
                                    "asks": [["0.1101", "80"]], "lastUpdateId": 1}}
        with patch.object(client, "call", side_effect=lambda path, params=None, **_: replies[path]):
            quote = client.entry_quote("RAVEUSDT", with_depth=True)
        self.assertEqual((quote["bid"], quote["ask"]), (.1099, .1101))
        self.assertEqual(quote["depth"]["mark"]["price"], .11)
        self.assertEqual(len(quote["depth"]["bids"]), 2)

    def test_crossed_book_is_rejected(self):
        client = Weex()
        replies = {"market/premiumIndex": [], "market/depth": {"bids": [["2", "1"]], "asks": [["1", "1"]]}}
        with patch.object(client, "call", side_effect=lambda path, params=None, **_: replies[path]):
            with self.assertRaises(ExchangeError):
                client.entry_quote("X", with_depth=True)


if __name__ == "__main__":
    unittest.main()


class VolumeForSizeTests(WeexExitDepthGateTests):
    """BOT_MIN_TURNOVER_MULTIPLE: the position may be at most 1/N of the coin's 24h volume."""

    def place_with_turnover(self, turnover):
        signal = Signal('T', 'Buy', 100, .5, 55, 95, turnover, 0, 99, 110)
        return self.engine.open_one(Mock(), self.bot, SimpleNamespace(exchange_name='WEEX'), '', '', signal, 250, 2.5)

    def test_skips_position_too_large_for_volume_and_keeps_others(self):
        self.client.entry_quote.return_value = self.book([[99.9, 1000]])
        with patch.object(settings, "bot_min_turnover_multiple", 50):
            db = Mock()
            signal = Signal('T', 'Buy', 100, .5, 55, 95, 1000, 0, 99, 110)
            self.assertIsNone(self.engine.open_one(db, self.bot, SimpleNamespace(exchange_name='WEEX'), '', '', signal, 250, 2.5))
            self.assertEqual(db.add.call_args.args[0].data["reason"], "low_volume_for_size")
            self.client.open_limit.assert_not_called()
            trade = self.place_with_turnover(10**9)
        self.assertIsNotNone(trade)
        with patch.object(settings, "bot_min_turnover_multiple", 0):
            self.assertIsNotNone(self.place_with_turnover(1000))
