"""Public estimates must use only the exposure and payments missing from the account ledger."""
import unittest
from decimal import Decimal
from unittest.mock import patch

from app.exchanges import bybit


class EstimatedFundingTests(unittest.TestCase):
    def test_signed_funding_and_partial_exit(self):
        sizes = {10000: Decimal("35.405"), 20000: Decimal("17.703")}
        def market(path, params):
            if path.endswith("funding/history"):
                return {"list": [{"symbol": "TAOUSDT", "fundingRateTimestamp": t, "fundingRate": r}
                                 for t, r in [(10000, "0.00004653"), (20000, "-0.00010366")]]}
            t = params["start"]
            return {"list": [[t, "175.86" if t == 10000 else "173.36"]]}
        with patch.object(bybit, "_public", side_effect=market):
            short = bybit.estimated_funding("TAOUSDT", "Sell", sizes)
            long = bybit.estimated_funding("TAOUSDT", "Buy", sizes)
        self.assertEqual(short["funding"], round(35.405*175.86*0.00004653 - 17.703*173.36*0.00010366, 6))
        self.assertEqual([e["qty"] for e in short["events"]], [35.405, 17.703])
        self.assertEqual(short["funding"], -long["funding"])

    def test_missing_rate_or_mark_leaves_funding_unresolved(self):
        rate = {"list": [{"symbol": "XUSDT", "fundingRateTimestamp": "5", "fundingRate": "0.1"}]}
        for replies in [[{"list": []}], [rate, {"list": []}]]:
            with patch.object(bybit, "_public", side_effect=replies):
                self.assertIsNone(bybit.estimated_funding("XUSDT", "Buy", {5: Decimal(2)}))

    def test_resting_orders_need_fill_times_for_a_funding_boundary(self):
        entry = dict(symbol="XUSDT", orderId="e", createdTime="100", updatedTime="200", cumExecQty="2")
        exit_order = dict(orderId="x", createdTime="290", updatedTime="300", cumExecQty="2")
        fill = dict(symbol="XUSDT", orderId="e", execType="Trade", execQty="1")
        rows = [dict(fill, execTime="125", execId="1"), dict(fill, execTime="175", execId="2")]
        for data, expected in [(rows, {150: 1}), (rows[:1], None), ([], None)]:
            with patch.object(bybit, "_pages", return_value=data):
                self.assertEqual(bybit.funding_exposure("k", "s", entry, [exit_order], [150]), expected)
