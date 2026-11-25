import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.bot.engine import Engine
from app.database import Base
from app.models import BotTrade, ExchangeConnection
from app.exchanges import ExchangeError

from app.exchanges import bybit


class TradeSettlementTests(unittest.TestCase):
    def setUp(self):
        self.entry = dict(symbol="XUSDT", orderId="entry", orderLinkId="bot-entry",
                          positionIdx=0, side="Buy", createdTime="100", updatedTime="110",
                          cumExecQty="2", cumExecValue="100", cumFeeDetail={"USDT": "0.02"})
        self.exit = dict(self.entry, orderId="exit", orderStatus="Filled", side="Sell",
                         reduceOnly=True, cumExecValue="102", updatedTime="120",
                         stopOrderType="TrailingStop", cumFeeDetail={"USDT": "0.05"})

    def settle(self, exits, ledger=(), executions=()):
        with patch.object(bybit, "_get", return_value={"list": [self.entry]}), patch.object(
                bybit, "_pages", side_effect=[[self.entry, *exits], ledger, executions]):
            return bybit.trade_settlement("k", "s", "XUSDT", self.entry["side"], 2, "bot-entry", 4000000)

    def test_real_fees_and_exact_exit(self):
        later = dict(self.exit, orderId="another", updatedTime="200", cumExecValue="90")
        result = self.settle([later, self.exit])
        self.assertEqual((result["exit_price"], result["pnl"], result["reason"]), (51, 1.93, "trailing_stop"))
        self.entry["side"], self.exit["side"] = "Sell", "Buy"
        self.assertEqual(self.settle([self.exit])["pnl"], -2.07)

    def test_incomplete_or_ambiguous_history_stays_pending(self):
        for orders in ([dict(self.exit, cumExecQty="1")],
                       [dict(self.entry, orderId="other", updatedTime="115"), self.exit],
                       [dict(self.exit, reduceOnly=False)]):
            with self.subTest(orders=orders):
                self.assertIsNone(self.settle(orders))

    def test_verified_exit_survives_missing_fee(self):
        result = self.settle([dict(self.exit, cumFeeDetail={})])
        self.assertEqual((result["pnl"], result["exit_price"], result["waiting_for"]), (None, 51, "fees"))
        result = self.settle([dict(self.exit, cumFeeDetail={}, cumExecFee="0")])
        self.assertEqual(result["pnl"], 1.98)

    def test_execution_fee_recovery_requires_all_fills(self):
        order = dict(self.exit, cumFeeDetail={})
        fill = dict(execId="one", orderId="exit", symbol="XUSDT", execType="Trade", execQty="1", execFee="0.03")
        self.assertIsNone(self.settle([order], executions=[fill, fill])["pnl"])
        self.assertEqual(self.settle([order], executions=[fill, dict(fill, execId="two")])["pnl"], 1.92)

    def test_ledger_matches_only_exit_and_does_not_double_deduct_fees(self):
        ledger = [dict(orderId="unrelated", closedSize="2", closedPnl="33"),
                  dict(orderId="exit", closedSize="2", closedPnl="1.87")]
        self.assertEqual(self.settle([dict(self.exit, updatedTime="3600120")], ledger)["pnl"], 1.87)

    def test_estimates_only_events_missing_from_the_account(self):
        events = [115, 117]
        with patch.object(bybit, "funding_events", return_value=events), \
                patch.object(bybit, "funding_exposure", return_value={115: 2, 117: 2}), \
                patch.object(bybit, "estimated_funding", return_value={"funding": 0.1, "events": []}) as estimate:
            paid = dict(symbol="XUSDT", type="SETTLEMENT", side="Buy", transactionTime="115",
                        currency="USDT", funding="-0.5", size="2")
            result = self.settle([self.exit], executions=[paid])
            self.assertEqual(result["pnl"], 1.53)
            self.assertTrue(result["funding_estimated"])
            estimate.assert_called_once_with("XUSDT", "Buy", {117: 2})
            confirmed = self.settle([self.exit], executions=[paid, dict(paid, transactionTime="117", funding="0.2")])
            self.assertEqual(confirmed["pnl"], 1.63)
            self.assertNotIn("funding_estimated", confirmed)

    def test_partial_closes_use_weighted_exit_and_all_fees(self):
        first = dict(self.exit, orderId="first", cumExecQty="1", cumExecValue="51", updatedTime="115")
        last = dict(self.exit, cumExecQty="1", cumExecValue="52")
        result = self.settle([last, first, first])
        self.assertEqual((result["exit_price"], result["pnl"]), (51.5, 2.88))

class FundingWindowTests(unittest.TestCase):
    def check_window(self, hours, next_hour=16, interval=4):
        history = {"list": [{"symbol": "CARVUSDT", "fundingRateTimestamp": str(h * 3600000)}
                            for h in hours]}
        ticker = {"list": [{"symbol": "CARVUSDT", "fundingIntervalHour": str(interval),
                            "nextFundingTime": str(next_hour * 3600000)}]}
        with patch.object(bybit, "_public", side_effect=[history, ticker]):
            return bybit.funding_events("CARVUSDT", 13 * 3600000 + 48 * 60000, 14 * 3600000 + 27000)

    def test_hour_rollover_without_funding(self):
        self.assertEqual(self.check_window([12, 8]), [])
        self.assertEqual(self.check_window([16, 12, 8]), [])

    def test_actual_or_unconfirmed_funding_stays_pending(self):
        self.assertEqual(self.check_window([14, 12], next_hour=18), [14 * 3600000])
        self.assertIsNone(self.check_window([]))
        self.assertIsNone(self.check_window([8]))
        self.assertIsNone(self.check_window([12], interval=1))

    def test_account_funding_matches_all_events_and_remaining_position(self):
        entry = dict(symbol="XUSDT", side="Buy", cumExecQty="2", createdTime="100", updatedTime="110")
        exits = [dict(cumExecQty="1", updatedTime="150"), dict(cumExecQty="1", updatedTime="200")]
        first = dict(type="SETTLEMENT", symbol="XUSDT", side="Buy", transactionTime="125",
                     currency="USDT", size="2", funding="-0.5")
        second = dict(first, transactionTime="175", size="1", funding="0.25")
        for rows, expected in [([first, second], {125: -0.5, 175: 0.25}), ([first], {125: -0.5}), ([first, first, second], None),
                               ([first, dict(second, size="2")], None)]:
            with self.subTest(rows=rows), patch.object(bybit, "funding_events", return_value=[125, 175]), patch.object(
                    bybit, "_pages", return_value=rows):
                sizes = bybit.funding_exposure("k", "s", entry, exits, [125, 175])
                self.assertEqual(sizes, {125: 2, 175: 1})
                self.assertEqual(bybit.trade_funding("k", "s", entry, exits, sizes), expected)


class PersistentRetryTests(unittest.TestCase):
    def test_estimated_trade_is_retried_after_restart_and_becomes_final(self):
        sql = create_engine("sqlite://")
        self.addCleanup(sql.dispose)
        Base.metadata.create_all(sql)
        client = Mock()
        estimated = dict(pnl=3, before_funding=4, funding=-1, funding_estimated=True,
                         source="order_fills_estimated_funding", funding_events=[], exit_price=51,
                         closed_ms=200000, reason="take_profit", exit_order_ids=["exit"])
        client.trade_settlement.side_effect = [estimated, ExchangeError("late"),
                                              dict(pnl=2, source="closed_pnl", exit_price=51,
                                                   closed_ms=200000, reason="take_profit")]
        with patch.object(bybit, "_site", return_value="demo trading"), Session(sql) as db:
            dt = datetime.fromtimestamp(100, timezone.utc)
            db.add(ExchangeConnection(user_id=1, exchange_name="Bybit", api_key_hint="test",
                                      api_key_encrypted="k", api_secret_encrypted="s", verified_at=dt))
            t = BotTrade(user_id=1, symbol="XUSDT", side="Buy", qty=2, leverage=1, margin=100,
                         entry_price=50, stop_loss=49, take_profit=51, order_link_id="one",
                         status="closed", network="demo trading", exchange_name="Bybit",
                         opened_at=dt, closed_at=dt, pnl=5, signal={"settlement": {"funding_estimated": True}})
            db.add(t)
            db.commit()
            for epoch, expected in [(1000, 3), (1001, 3), (4600, 3), (8200, 2), (20000, 2)]:
                worker = Engine(client=client, clock=lambda: epoch)
                worker.keys = Mock(return_value=(None, "k", "s"))
                worker.retry_settlement(db)
                db.commit()
                self.assertEqual(t.pnl, expected)
            self.assertEqual(client.trade_settlement.call_count, 3)
            self.assertEqual(t.signal["settlement"], {"source": "closed_pnl"})

    def test_restart_keeps_verified_exit_and_does_not_block_other_trades(self):
        sql = create_engine("sqlite://")
        self.addCleanup(sql.dispose)
        Base.metadata.create_all(sql)
        now = datetime.fromtimestamp(1000, timezone.utc)
        client = Mock()
        partial = dict(pnl=None, before_funding=2, waiting_for="funding", exit_price=51, closed_ms=200000,
                       reason="take_profit", exit_order_ids=["exit"])
        final = dict(partial, pnl=0, funding=-2, source="order_fills")
        client.trade_settlement.side_effect = [partial, final, ExchangeError("late"), final]
        def retry(epoch):
            worker = Engine(client=client, clock=lambda: epoch)
            worker.keys = Mock(return_value=(None, "k", "s"))
            with Session(sql) as db:
                worker.retry_settlement(db)
                db.commit()
        with patch.object(bybit, "_site", return_value="demo trading"), Session(sql) as db:
            db.add(ExchangeConnection(user_id=1, exchange_name="Bybit", api_key_hint="test",
                                      api_key_encrypted="k", api_secret_encrypted="s", verified_at=now))
            for link in ("one", "two"):
                db.add(BotTrade(user_id=1, symbol="XUSDT", side="Buy", qty=2, leverage=1, margin=100,
                                entry_price=50, stop_loss=49, take_profit=51, order_link_id=link,
                                status="closed", network="demo trading", exchange_name="Bybit",
                                opened_at=datetime.fromtimestamp(100, timezone.utc), closed_at=now))
            db.commit()
            retry(1000)
            retry(1001)
            retry(1010)
            self.assertEqual(client.trade_settlement.call_count, 2)
            retry(1015)
            t = db.get(BotTrade, 1)
            self.assertEqual((t.exit_price, t.pnl, t.signal["settlement"]["before_funding"]), (51, None, 2))
            self.assertEqual(t.signal["settlement"]["next_retry_at"], 1045)
            self.assertEqual(db.get(BotTrade, 2).pnl, 0)
            retry(1045)
            retry(5000)
            db.refresh(t)
            self.assertEqual((t.pnl, t.exit_price, t.closed_at.replace(tzinfo=timezone.utc).timestamp()), (0, 51, 200))
            self.assertNotIn("waiting_for", t.signal["settlement"])
            self.assertEqual(client.trade_settlement.call_count, 4)
