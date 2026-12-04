import unittest
import unittest.mock
from types import SimpleNamespace
from unittest.mock import Mock
from app.bot.engine import Engine
from app.exchanges.bingx import BingX


class StopCase(unittest.TestCase):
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


class ProtectionTests(StopCase):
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


class KnownStopTests(StopCase):
    """BingX's open-orders list can come back empty while BingX is degraded (27 Nov: 24 TRX stops)."""

    def setUp(self):
        super().setUp()
        self.c.open_orders.return_value = []
        self.c.stop_reference.return_value = 2.9  # short, stop 3: not crossed
        self.t.signal["stop_check"] = dict(verified_at=1000, qty=4, order_id="ok", placed={"ok": 1000})

    def test_live_known_stop_is_not_sent_again(self):
        self.c.order_row.return_value = self.row
        self.run_check()
        self.c.place_stop.assert_not_called()
        self.assertEqual(self.t.signal["stop_check"]["order_id"], "ok")
        self.assertFalse(self.e.protection_pending([self.t]))

    def test_recent_stop_not_yet_visible_waits(self):
        self.t.signal["stop_check"] = dict(retry_at=0, submitted="new", placed={"new": 12300})
        self.c.order_row.return_value = None
        self.run_check()
        self.c.place_stop.assert_not_called()
        self.assertTrue(self.e.protection_pending([self.t]))

    def test_old_unfound_stop_is_replaced(self):
        self.c.order_row.return_value = None
        self.c.place_stop.return_value = "new"
        self.run_check()
        self.c.place_stop.assert_called_once()
        self.assertNotIn("ok", self.t.signal["stop_check"]["placed"])

    def test_cancelled_known_stop_is_replaced(self):
        self.c.order_row.return_value = dict(self.row, status="CANCELLED")
        self.c.place_stop.return_value = "new"
        self.run_check()
        self.c.place_stop.assert_called_once()
        self.assertEqual(self.t.signal["stop_check"]["submitted"], "new")

    def test_crossed_price_still_closes_while_waiting(self):
        self.t.signal["stop_check"] = dict(retry_at=0, submitted="new", placed={"new": 12300})
        self.c.order_row.return_value = None
        self.c.stop_reference.return_value = 3.1
        self.c.close_market.return_value = "closed"
        self.run_check()
        self.assertEqual(self.t.status, "closing")

    def test_duplicates_are_cancelled_keeping_tracked_one(self):
        self.c.open_orders.return_value = [dict(self.row, orderId="dup1"), self.row, dict(self.row, orderId="dup2")]
        self.run_check()
        cancelled = [call.args[3] for call in self.c.cancel_order.call_args_list]
        self.assertEqual(cancelled, ["dup1", "dup2"])
        self.assertEqual(self.t.signal["stop_check"]["order_id"], "ok")
        self.c.place_stop.assert_not_called()


class SharedOrderListTests(unittest.TestCase):
    """3-4 Dec: one open-orders request per coin every check made BingX block the endpoint for 5 minutes (18 times)."""

    def setUp(self):
        from unittest.mock import patch
        self.now = [1000.0]
        patcher = patch("app.exchanges.bingx.time.time", lambda: self.now[0])
        patcher.start()
        self.addCleanup(patcher.stop)
        self.b = BingX()
        self.rows = [dict(symbol="NEAR-USDT", orderId="a"), dict(symbol="TRX-USDT", orderId="b")]
        self.sent = []

        def call(path, params=None, *, auth=None, method="GET", timeout=8):
            self.sent.append((path, dict(params or {}), method))
            if method != "GET":
                self.b.open_orders_cache.clear()
                return {"orderId": "new"}
            if isinstance(self.reply, Exception):
                raise self.reply
            return {"orders": self.reply}
        self.b.call = call
        self.reply = self.rows

    def test_one_request_serves_every_coin(self):
        self.assertEqual([r["orderId"] for r in self.b.open_orders("k", "s", "NEARUSDT")], ["a"])
        self.assertEqual([r["orderId"] for r in self.b.open_orders("k", "s", "TRXUSDT")], ["b"])
        self.assertEqual(self.b.open_orders("k", "s", "BTCUSDT"), [])
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0][1], {})  # no symbol: the whole account

    def test_list_refreshes_after_reuse_window(self):
        self.b.open_orders("k", "s", "NEARUSDT")
        self.now[0] += 10
        self.b.open_orders("k", "s", "NEARUSDT")
        self.assertEqual(len(self.sent), 2)

    def test_write_drops_cached_list(self):
        from app.exchanges import bingx
        b = BingX()
        b.open_orders_cache[bingx.account("k")] = (self.now[0], [])
        with unittest.mock.patch("app.exchanges.bingx.request_json", return_value={"code": 0, "data": {}}):
            b.call("swap/v2/trade/order", {"symbol": "NEAR-USDT"}, auth=("k", "s"), method="POST")
        self.assertNotIn(bingx.account("k"), b.open_orders_cache)

    def test_block_pauses_requests_until_unblock_time(self):
        from app.exchanges.base import ExchangeError
        self.reply = ExchangeError("BingX rejected the request (code 100410): code:100410:The endpoint trigger "
                                   "frequency limit rule is currently in the disabled period and will be "
                                   "unblocked after 0001300000000.", code=100410)
        messages = []
        for step in (0, 5, 5, 100):
            self.now[0] += step
            with self.assertRaises(ExchangeError) as raised:
                self.b.open_orders("k", "s", "NEARUSDT")
            messages.append(str(raised.exception))
        self.assertEqual(len(self.sent), 1)  # nothing more sent while blocked
        self.assertEqual(len(set(messages)), 1)  # same text: one warning per trade per block
        self.assertIn("paused until", messages[0])
        self.now[0] = 1300001
        self.reply = self.rows
        self.assertEqual(len(self.b.open_orders("k", "s", "NEARUSDT")), 1)
        self.assertEqual(len(self.sent), 2)

    def test_plain_rate_limit_pauses_a_minute(self):
        from app.exchanges.base import ExchangeError
        self.reply = ExchangeError("BingX rejected the request (code 100410): rate limited.", code=100410)
        with self.assertRaises(ExchangeError):
            self.b.open_orders("k", "s", "NEARUSDT")
        self.now[0] += 59
        with self.assertRaises(ExchangeError):
            self.b.open_orders("k", "s", "NEARUSDT")
        self.assertEqual(len(self.sent), 1)
        self.now[0] += 2
        self.reply = self.rows
        self.b.open_orders("k", "s", "NEARUSDT")
        self.assertEqual(len(self.sent), 2)

    def test_engine_records_one_warning_per_block(self):
        from unittest.mock import patch
        from app.exchanges.base import ExchangeError
        c = Mock()
        c.open_orders.side_effect = ExchangeError("BingX rate limit: stop checks paused until 20:32:53 UTC.", 502, 100410)
        clock = [5000]
        e = Engine(client=c, venue_name="BingX", clock=lambda: clock[0])
        t = SimpleNamespace(id=1, user_id=2, symbol="NEARUSDT", side="Sell", qty=4, stop_loss=3, status="open",
                            signal={"instrument": {"tick": .01, "qty_step": 1}})
        with patch("app.bot.engine.record") as record, patch("app.bot.engine.settings.bot_trigger_price", "LastPrice"):
            for _ in range(5):
                e.verify_stop(Mock(), t, {"size": 4}, "k", "s")
                clock[0] += 5
        self.assertEqual(record.call_count, 1)
