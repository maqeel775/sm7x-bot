import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.bot.engine import Engine
from app.exchanges import bybit, ExchangeError


class CrossedTrailingTests(unittest.TestCase):
    def setUp(self):
        self.post = self.enterContext(patch.object(bybit, "_post"))
        self.ticker = self.enterContext(patch.object(bybit, "_public"))
        self.rejected = ExchangeError("TrailingProfit:25000000 set for Buy position should greater than "
                                      "session_average_price:24900000??LastPrice and last_price:25300000", code=10001)

    def arm(self, side):
        return bybit.set_trailing_stop("key", "secret", "CYBERUSDT", "0.0001", "0.2500", side=side)

    def test_crossed_activation_uses_immediate_trail_with_same_distance(self):
        for side, last in [("Buy", "0.2530"), ("Sell", "0.2480"), ("Buy", "0.2500")]:
            with self.subTest(side=side, last=last):
                self.post.reset_mock()
                self.post.side_effect = [self.rejected, {}]
                self.ticker.return_value = {"list": [{"symbol": "CYBERUSDT", "lastPrice": last}]}
                self.assertEqual(self.arm(side), "immediate")
                first, second = [call.args[-1] for call in self.post.call_args_list]
                self.assertEqual(first["activePrice"], "0.2500")
                self.assertEqual(second, {"category": "linear", "symbol": "CYBERUSDT",
                                          "tpslMode": "Full", "positionIdx": 0, "trailingStop": "0.0001"})

    def test_reversal_or_unusable_price_does_not_arm_early(self):
        for side, last in [("Buy", "0.2499"), ("Sell", "0.2501"), ("Buy", ""), ("Sell", "0")]:
            with self.subTest(side=side, last=last):
                self.post.reset_mock()
                self.post.side_effect = self.rejected
                self.ticker.return_value = {"list": [{"symbol": "CYBERUSDT", "lastPrice": last}]}
                with self.assertRaises(ExchangeError):
                    self.arm(side)
                self.assertEqual(self.post.call_count, 1)

    def test_exchange_must_accept_immediate_registration(self):
        self.post.side_effect = [self.rejected, ExchangeError("position already closed", code=110001)]
        self.ticker.return_value = {"list": [{"symbol": "CYBERUSDT", "lastPrice": "0.2530"}]}
        with self.assertRaisesRegex(ExchangeError, "already closed"):
            self.arm("Buy")
        self.assertEqual(self.post.call_count, 2)

    def test_normal_registration_and_unrelated_errors_do_not_fetch_ticker(self):
        self.assertEqual(self.arm("Buy"), "conditional")
        self.post.side_effect = ExchangeError("invalid distance", code=10001)
        with self.assertRaises(ExchangeError):
            self.arm("Buy")
        self.ticker.assert_not_called()

    def test_worker_retries_failure_and_preserves_confirmed_trail_after_restart(self):
        client = Mock()
        client.set_trailing_stop.side_effect = [self.rejected, "immediate"]
        clock = Mock(return_value=100)
        trade = SimpleNamespace(signal={"taker_fee_rate": .00055}, entry_price=.249, side="Buy", id=1, symbol="CYBERUSDT")
        args = (Mock(), SimpleNamespace(user_id=1), "k", "s", trade, {"tick": .0001})
        def run():
            return Engine(client=client, clock=clock).add_trailing_stop(*args)
        self.assertIsNone(run())
        clock.return_value = 105
        self.assertIsNone(run())
        client.set_trailing_stop.assert_called_once()
        clock.return_value = 150
        trade.signal["trailing"] = run()
        self.assertTrue(trade.signal["trailing"]["immediate"])
        self.assertEqual(run(), trade.signal["trailing"])
        self.assertEqual(client.set_trailing_stop.call_count, 2)
        client.set_take_profit.assert_not_called()
