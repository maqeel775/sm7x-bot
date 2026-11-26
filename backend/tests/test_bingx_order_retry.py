import unittest
from unittest.mock import Mock, patch

from app.exchanges.bingx import BingX
from app.exchanges import ExchangeError


class OrderRetryTests(unittest.TestCase):
    def test_cancel_races_fill_then_lookup_recovers_partial_from_history(self):
        client = BingX()
        missing = ExchangeError("order not exist", code=109421)
        row = dict(symbol="ON-USDT", orderId="7", status="CANCELLED", executedQty="2", avgPrice="1")
        client.call = Mock(side_effect=[missing, missing, {"orders": [dict(row, orderId="8"), row]},
                                        {"orders": [row]}])
        for _ in range(2):
            with self.assertRaises(ExchangeError):
                client.cancel_order("k", "s", "ONUSDT", "7")
        for _ in range(2):
            state = client.order_state("k", "s", "ONUSDT", "7")
            self.assertEqual((state["status"], state["filled_qty"]), ("Cancelled", 2))
        self.assertEqual(client.call.call_count, 4)

    def test_rate_limit_honours_deadline_and_scopes_to_account_and_method(self):
        client = BingX()
        client.call = Mock(side_effect=[ExchangeError("retry after time: 1795651904228", code=109429),
                                        {}, {}, {}])
        with patch("app.exchanges.bingx.time.time", return_value=1795651800):
            for oid in ("1", "2"):
                with self.assertRaises(ExchangeError):
                    client.order_request("k", "s", "ON-USDT", oid)
            client.order_request("other", "s", "ON-USDT", "2")
            client.cancel_order("k", "s", "ONUSDT", "2")
        with patch("app.exchanges.bingx.time.time", return_value=1795651905):
            client.order_request("k", "s", "ON-USDT", "2")
        self.assertEqual(client.call.call_count, 4)
