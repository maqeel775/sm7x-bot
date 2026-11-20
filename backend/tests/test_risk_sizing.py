"""Regression checks at the normal order entry point; no network or database writes."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.bot.engine import Engine
from app.bot.strategy import Signal, stop_loss_cost
from app.bot.backtest import Variant, simulate, MINUTE
from app.config import settings
from app.exchanges import ExchangeError


class RiskSizingTests(unittest.TestCase):
    def setUp(self):
        policy = patch.object(settings, 'bot_exit_policy', 'legacy')
        policy.start()
        self.addCleanup(policy.stop)
        # Sizing is checked with wide stops here; the stop-distance cap has its own tests.
        cap = patch.object(settings, 'bot_max_stop_percent', 0)
        cap.start()
        self.addCleanup(cap.stop)

    def open(self, side="Buy", atr=1, minimum=0.001, step=0.001, max_qty=1000, margin=250, budget=2.5, max_leverage=5, market_results=None):
        client = Mock()
        client.entry_executions.return_value = []
        client.taker_fee_rate.return_value = .00055
        client.open_market.return_value = "test-order"
        client.open_market.side_effect = market_results
        client.open_positions.return_value = []
        engine = Engine(client=client)
        engine.instrument_rules = {"TEST": dict(max_leverage=max_leverage, max_market_qty=max_qty,
                                                qty_step=step, min_qty=minimum, min_notional=5, tick=.01)}
        signal = Signal("TEST", side, 100, atr, 55, 95, 1000000, 0)
        trade = engine.open_one(Mock(), SimpleNamespace(user_id=1),
                                SimpleNamespace(exchange_name="bybit"), "", "", signal, margin, budget)
        return trade, client

    def test_stop_budget_includes_fees_execution_and_quantity_rounding(self):
        for side in ("Buy", "Sell"):
            for atr in (.1, 1, 3):
                with self.subTest(side=side, atr=atr):
                    trade, client = self.open(side, atr)
                    risk = trade.qty * stop_loss_cost(100, trade.stop_loss, .00055, settings.bot_risk_slippage_percent)
                    self.assertLessEqual(risk, 2.5)
                    self.assertGreater(risk, 2.45)
                    self.assertAlmostEqual(trade.margin, trade.qty * 100 / trade.leverage)
                    client.open_market.assert_called_once()

    def test_usdt_cap_limits_each_new_trade(self):
        with patch.object(settings, 'bot_max_risk_usdt', 10):
            for side in ("Buy", "Sell"):
                for budget in (3, 81.72):
                    trade, _ = self.open(side=side, budget=budget, margin=5000)
                    self.assertEqual(trade.signal["risk"]["budget_usdt"], min(10, budget))
                    self.assertLessEqual(trade.signal["risk"]["estimated_loss_usdt"], min(10, budget))

    def test_below_exchange_minimum_skips_without_rounding_up(self):
        trade, client = self.open(minimum=10)
        self.assertIsNone(trade)
        client.open_market.assert_not_called()
        client.set_leverage.assert_not_called()

    def test_margin_and_max_order_quantity_are_respected(self):
        trade, _ = self.open(margin=2, max_qty=100)
        self.assertLessEqual(trade.margin + trade.qty * 100 * .00055, 2)
        trade, _ = self.open(max_qty=.1)
        self.assertLessEqual(trade.qty, .1)

    def test_equity_margin_uses_margin_and_caps_leverage_per_symbol(self):
        with patch.object(settings, 'bot_sizing_mode', 'equity_margin'), patch.object(settings, 'bot_leverage', 15):
            trade, client = self.open(margin=50, budget=.01, max_leverage=20)
            self.assertLessEqual(trade.margin + trade.qty * 100 * .00055, 50)
            self.assertGreater(trade.margin, 49)
            client.set_leverage.assert_called_once_with('', '', 'TEST', 15)
            for ceiling in (10, 4.9):
                trade, client = self.open(max_leverage=ceiling)
                self.assertEqual(trade.leverage, ceiling)
                client.set_leverage.assert_called_once_with('', '', 'TEST', ceiling)
                self.assertAlmostEqual(trade.margin, trade.qty * 100 / ceiling)

    def test_explicit_tier_rejection_reprices_quantity_once(self):
        rejected = ExchangeError("Adjust your leverage to 4.9 or below", code=110090)
        with patch.object(settings, 'bot_sizing_mode', 'equity_margin'), patch.object(settings, 'bot_leverage', 15):
            trade, client = self.open(max_leverage=20, market_results=[rejected, 'accepted'])
            self.assertEqual(trade.leverage, 4.9)
            first, second = client.open_market.call_args_list
            self.assertLess(float(second.args[4]), float(first.args[4]))
            self.assertLessEqual(trade.margin + trade.qty * 100 * .00055, 250)

    def test_zero_quantity_is_skipped(self):
        trade, client = self.open(step=100, minimum=0)
        self.assertIsNone(trade)
        client.open_market.assert_not_called()

    def test_wider_stop_reduces_quantity(self):
        narrow, _ = self.open(atr=.1)
        wide, _ = self.open(atr=3)
        self.assertLess(wide.qty, narrow.qty)

    def test_actual_fill_updates_recorded_risk(self):
        trade, client = self.open()
        engine = Engine(client=client)
        engine.sync_fill_target(Mock(), SimpleNamespace(user_id=1), "", "", trade,
                                {"entry_price": 100.1, "size": trade.qty, "take_profit": 0}, {"tick": .01})
        risk = trade.signal["risk"]
        self.assertEqual(risk["budget_usdt"], 2.5)
        self.assertAlmostEqual(risk["estimated_loss_usdt"], trade.qty * stop_loss_cost(
            100.1, trade.stop_loss, .00055, settings.bot_risk_slippage_percent))

    def test_replay_uses_risk_sizing_and_shows_gap_can_exceed_budget(self):
        for opening, exceeds in [(100, False), (90, True)]:
            series = {"T": [(0, 100, 100, 100, 100, 1), (MINUTE, opening, 100, 89, 99, 1)]}
            with patch("app.bot.backtest.summarize", side_effect=lambda trades, *args: trades):
                trades = simulate(series, {"T": [(0, "Buy", 102, 99)]}, {"T": 0}, 1, 5000, .055,
                                  Variant(risk_percent=.05, trailing_distance_percent=0))
            self.assertEqual(len(trades), 1)
            self.assertEqual(-trades[0]["pnl"] > 2.5, exceeds)


if __name__ == "__main__":
    unittest.main()
