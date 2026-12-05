"""BingX must hold bot positions on cross margin: DOGE (6 Dec) opened isolated and was liquidated before its stop."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.bot.engine import Engine
from app.exchanges.base import ExchangeError
from app.exchanges.bingx import BingX


class EntryMarginTests(unittest.TestCase):
    def run_prepare(self, answers):
        client = BingX()
        calls = []

        def fake(path, params=None, auth=None, method="GET"):
            calls.append((path, method, dict(params or {})))
            if path == "swap/v2/trade/marginType" and method == "GET":
                return {"marginType": answers.pop(0)}
            return {}

        with patch.object(client, "call", side_effect=fake), patch.object(client, "hedge", return_value=True), \
                patch("app.exchanges.bingx.settings.bot_margin_mode", "cross"):
            client.prepare_leverage("k", "s", "DOGEUSDT", 15, "Sell")
        return calls

    def test_already_cross_reads_the_mode_once(self):
        calls = self.run_prepare(["CROSSED"])
        self.assertEqual([c[:2] for c in calls], [("swap/v2/trade/marginType", "GET"), ("swap/v2/trade/leverage", "POST")])

    def test_switch_is_read_back_before_entry(self):
        calls = self.run_prepare(["ISOLATED", "CROSSED"])
        self.assertEqual([c[1] for c in calls if c[0] == "swap/v2/trade/marginType"], ["GET", "POST", "GET"])
        self.assertEqual(calls[-1][0], "swap/v2/trade/leverage")

    def test_switch_that_did_not_take_blocks_the_entry(self):
        with self.assertRaises(ExchangeError) as raised:
            self.run_prepare(["ISOLATED", "ISOLATED"])
        self.assertIn("DOGE-USDT", raised.exception.message)

    def test_open_positions_reports_isolated(self):
        row = dict(symbol="DOGE-USDT", positionAmt="-1000", positionSide="SHORT", avgPrice="0.045",
                   unrealizedProfit="-1", markPrice="0.046", leverage="15", isolated=True)
        with patch.object(BingX, "call", return_value=[row, dict(row, symbol="TRX-USDT", isolated=False)]):
            found = BingX().open_positions("k", "s")
        self.assertEqual([p["isolated"] for p in found], [True, False])


class IsolatedPositionTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.close_market.return_value = "close-1"
        self.engine = Engine(client=self.client, venue_name="BingX", clock=lambda: 1)
        self.trade = SimpleNamespace(id=5, user_id=10, symbol="DOGEUSDT", side="Sell", qty=1000, status="open",
                                     exit_reason=None, signal={"instrument": {"qty_step": 1, "tick": 0.00001}})
        self.bot = SimpleNamespace(user_id=10)
        self.db = Mock()

    def check(self, position, mode="cross"):
        with patch("app.bot.engine.settings.bot_margin_mode", mode):
            return self.engine.close_if_isolated(self.db, self.bot, "k", "s", self.trade, position)

    def test_isolated_position_is_closed(self):
        self.assertTrue(self.check(dict(size=1000, isolated=True, mark_price=0.046)))
        self.client.close_market.assert_called_once()
        self.assertEqual(self.client.close_market.call_args.args[2:5], ("DOGEUSDT", "Sell", "1000"))
        self.assertEqual((self.trade.status, self.trade.exit_reason), ("closing", "isolated_margin"))
        self.assertEqual(self.trade.signal["close_order_id"], "close-1")

    def test_cross_position_is_left_alone(self):
        self.assertFalse(self.check(dict(size=1000, isolated=False)))
        self.assertFalse(self.check(dict(size=1000)))
        self.client.close_market.assert_not_called()
        self.assertEqual(self.trade.status, "open")

    def test_isolated_mode_setting_keeps_isolated_positions(self):
        self.assertFalse(self.check(dict(size=1000, isolated=True), mode="isolated"))
        self.client.close_market.assert_not_called()

    def test_failed_close_is_recorded_once_and_retried(self):
        self.client.close_market.side_effect = ExchangeError("rate limited")
        self.assertFalse(self.check(dict(size=1000, isolated=True)))
        self.assertFalse(self.check(dict(size=1000, isolated=True)))
        self.assertEqual(self.client.close_market.call_count, 2)
        self.assertEqual(self.db.add.call_count, 1)
        self.assertEqual(self.trade.status, "open")


if __name__ == "__main__":
    unittest.main()
