"""A trade whose exit and fees are verified settles with estimated funding when the
account ledger has not recorded the funding after six hours."""
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.bot.engine import FUNDING_FALLBACK_MS, Engine
from app.exchanges import bybit

OPENED = datetime(2026, 11, 24, 21, 6, 18, tzinfo=timezone.utc)
CLOSED_MS = int(datetime(2026, 11, 24, 22, 4, 47, tzinfo=timezone.utc).timestamp() * 1000)
FUNDING_MS = int(datetime(2026, 11, 24, 22, tzinfo=timezone.utc).timestamp() * 1000)


class EstimatedFundingTests(unittest.TestCase):
    def public(self, path, params=None, **_):
        if path == "/v5/market/funding/history":
            return {"list": [{"symbol": "INITUSDT", "fundingRateTimestamp": str(FUNDING_MS), "fundingRate": "0.0008"}]}
        if path == "/v5/market/mark-price-kline":
            return {"list": [[str(FUNDING_MS), "0.08600", "0.0861", "0.0859", "0.0860"]]}
        raise AssertionError(path)

    def test_short_receives_a_positive_rate_at_the_mark_price(self):
        with patch.object(bybit, "funding_events", return_value=[FUNDING_MS]), \
                patch.object(bybit, "_public", side_effect=self.public):
            result = bybit.estimated_funding("INITUSDT", "Sell", 161200, CLOSED_MS - 3_500_000, CLOSED_MS)
        self.assertAlmostEqual(result["funding"], 161200 * 0.086 * 0.0008, places=6)
        with patch.object(bybit, "funding_events", return_value=[FUNDING_MS]), \
                patch.object(bybit, "_public", side_effect=self.public):
            self.assertAlmostEqual(bybit.estimated_funding("INITUSDT", "Buy", 161200, 0, CLOSED_MS)["funding"],
                                   -161200 * 0.086 * 0.0008, places=6)

    def test_unknown_schedule_or_missing_rate_gives_no_estimate(self):
        with patch.object(bybit, "funding_events", return_value=None):
            self.assertIsNone(bybit.estimated_funding("INITUSDT", "Sell", 1, 0, CLOSED_MS))
        with patch.object(bybit, "funding_events", return_value=[FUNDING_MS + 3_600_000]), \
                patch.object(bybit, "_public", side_effect=self.public):
            self.assertIsNone(bybit.estimated_funding("INITUSDT", "Sell", 1, 0, CLOSED_MS))


class SettlementFallbackTests(unittest.TestCase):
    def settle_after(self, hours, estimate={"funding": 11.09, "events": [{"time_ms": FUNDING_MS}]}):
        client = Mock()
        client.trade_settlement.return_value = {
            "exit_price": 0.08591, "closed_ms": CLOSED_MS, "reason": "trailing_stop", "exit_order_ids": ["x"],
            "pnl": None, "before_funding": 40.1475, "waiting_for": "funding"}
        client.estimated_funding.return_value = estimate
        now = datetime.fromtimestamp(CLOSED_MS / 1000, timezone.utc) + timedelta(hours=hours)
        engine = Engine(client=client, clock=lambda: now.timestamp())
        trade = SimpleNamespace(symbol="INITUSDT", side="Sell", qty=161200, order_link_id="link", exit_reason="trailing_stop",
                                opened_at=OPENED, closed_at=None, exit_price=None, pnl=None, signal={})
        return engine.settle(trade, "k", "s"), trade, client

    def test_waits_for_the_ledger_for_six_hours(self):
        settled, trade, client = self.settle_after(5.9)
        self.assertFalse(settled)
        self.assertIsNone(trade.pnl)
        self.assertEqual(trade.signal["settlement"]["waiting_for"], "funding")
        client.estimated_funding.assert_not_called()

    def test_then_settles_with_estimated_funding(self):
        settled, trade, client = self.settle_after(6)
        self.assertTrue(settled)
        self.assertAlmostEqual(trade.pnl, 40.1475 + 11.09, places=4)
        settlement = trade.signal["settlement"]
        self.assertTrue(settlement["funding_estimated"])
        self.assertEqual(settlement["source"], "order_fills_estimated_funding")
        self.assertEqual(client.estimated_funding.call_args.args[:3], ("INITUSDT", "Sell", 161200))
        self.assertEqual(client.estimated_funding.call_args.args[3], int(OPENED.timestamp() * 1000))
        self.assertEqual(FUNDING_FALLBACK_MS, 6 * 3_600_000)

    def test_keeps_waiting_when_no_estimate_is_possible(self):
        settled, trade, _ = self.settle_after(8, estimate=None)
        self.assertFalse(settled)
        self.assertIsNone(trade.pnl)


if __name__ == "__main__":
    unittest.main()
