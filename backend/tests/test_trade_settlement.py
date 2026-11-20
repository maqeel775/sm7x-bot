import unittest
from unittest.mock import patch

from app.exchanges import bybit


class TradeSettlementTests(unittest.TestCase):
    def setUp(self):
        self.entry = dict(symbol="XUSDT", orderId="entry", orderLinkId="bot-entry",
                          positionIdx=0, side="Buy", createdTime="100", updatedTime="110",
                          cumExecQty="2", cumExecValue="100", cumFeeDetail={"USDT": "0.02"})
        self.exit = dict(self.entry, orderId="exit", orderStatus="Filled", side="Sell",
                         reduceOnly=True, cumExecValue="102", updatedTime="120",
                         stopOrderType="TrailingStop", cumFeeDetail={"USDT": "0.05"})

    def settle(self, exits, ledger=()):
        with patch.object(bybit, "_get", return_value={"list": [self.entry]}), patch.object(
                bybit, "_pages", side_effect=[[self.entry, *exits], ledger]):
            return bybit.trade_settlement("k", "s", "XUSDT", self.entry["side"], 2, "bot-entry", 4000000)

    def test_real_fees_and_exact_exit(self):
        later = dict(self.exit, orderId="another", updatedTime="200", cumExecValue="90")
        result = self.settle([later, self.exit])
        self.assertEqual((result["exit_price"], result["pnl"], result["reason"]), (51, 1.93, "trailing_stop"))
        self.entry["side"], self.exit["side"] = "Sell", "Buy"
        self.assertEqual(self.settle([self.exit])["pnl"], -2.07)

    def test_incomplete_or_ambiguous_history_stays_pending(self):
        for orders in ([dict(self.exit, cumExecQty="1")], [dict(self.exit, cumFeeDetail={})],
                       [dict(self.entry, orderId="other", updatedTime="115"), self.exit],
                       [dict(self.exit, updatedTime="3600120")]):
            with self.subTest(orders=orders):
                self.assertIsNone(self.settle(orders))

    def test_ledger_matches_only_exit_and_does_not_double_deduct_fees(self):
        ledger = [dict(orderId="unrelated", closedSize="2", closedPnl="33"),
                  dict(orderId="exit", closedSize="2", closedPnl="1.87")]
        self.assertEqual(self.settle([dict(self.exit, updatedTime="3600120")], ledger)["pnl"], 1.87)

    def test_partial_closes_use_weighted_exit_and_all_fees(self):
        first = dict(self.exit, orderId="first", cumExecQty="1", cumExecValue="51", updatedTime="115")
        last = dict(self.exit, cumExecQty="1", cumExecValue="52")
        result = self.settle([last, first, first])
        self.assertEqual((result["exit_price"], result["pnl"]), (51.5, 2.88))
