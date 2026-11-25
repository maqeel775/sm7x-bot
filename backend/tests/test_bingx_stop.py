import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from app.bot.engine import Engine
from app.exchanges.bingx import BingX


class ProtectionTests(unittest.TestCase):
    def setUp(self):
        self.c = Mock()
        self.c.matching_stop = BingX.matching_stop
        self.e = Engine(client=self.c, venue_name="BingX", clock=lambda: 12345)
        self.t = SimpleNamespace(id=1, user_id=2, symbol="NEARUSDT", side="Sell", qty=4,
                                 stop_loss=3, status="open", signal={"instrument": {"tick": .01, "qty_step": 1}})
        self.db = Mock()
        self.row = dict(symbol="NEAR-USDT", side="BUY", positionSide="SHORT", type="STOP_MARKET",
                        status="NEW", stopPrice=3, origQty=4, workingType="CONTRACT_PRICE", orderId="ok")

    def run_check(self):
        from unittest.mock import patch
        with patch("app.bot.engine.settings.bot_trigger_price", "LastPrice"):
            self.e.verify_stop(self.db, self.t, {"size": 4}, "k", "s")

    def test_missing_then_confirmed_survives_restart(self):
        self.c.open_orders.side_effect = [[], [self.row]]
        self.c.stop_reference.return_value = 2.9
        self.run_check()
        self.assertFalse(self.e.protection_pending([self.t]))
        self.e = Engine(client=self.c, venue_name="BingX", clock=lambda: 12346)
        self.run_check()
        self.c.place_stop.assert_called_once()

    def test_undersized_stop_after_cross(self):
        self.c.open_orders.return_value = [dict(self.row, origQty=1)]
        self.c.stop_reference.return_value = 3.1
        self.c.close_market.return_value = "closed"
        self.run_check()
        self.assertEqual(self.t.status, "closing")
        self.assertTrue(self.e.protection_pending([self.t]))
        self.c.place_stop.assert_not_called()
