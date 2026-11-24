import unittest
from datetime import timedelta
from types import SimpleNamespace

from app.bot.exit_depth import decision
from app.bot.paper_comparison import START, END, compare_depth


class ExitDepthTests(unittest.TestCase):
    def decide(self, side="Buy", levels=None, fee=.001, **kwargs):
        book = {"bids": [[99.9, 5], [96., 15]], "asks": [[100.1, 5], [104., 15]]}
        book["mark"] = dict(price=kwargs.get("mark", 100), observed_ms=9900)
        if levels is not None:
            book["bids" if side == "Buy" else "asks"] = levels
        return decision(side, 100., 10., fee,
                        dict(qty_step=1, min_qty=1, min_notional=1),
                        dict(execution_percent=.05, buffer_percent=.05),
                        dict(first_trigger=101 if side == "Buy" else 99,
                             planned_loss=kwargs.get("loss", 10), trail_enabled=True, decision_ms=10000),
                        dict(bid=99.9, ask=100.1, exchange_ms=kwargs.get("stamp", 9900)), book, enforce=kwargs.get("enforce", False))

    def test_walks_correct_exit_side_and_only_consumes_needed_size(self):
        for side, expected in (("Buy", 97.95), ("Sell", 102.05)):
            result = self.decide(side)
            self.assertAlmostEqual(result["full"]["exit_vwap"], expected)
            self.assertEqual(result["action"], "reduce")
            self.assertEqual(result["paper_qty"], 5)
            self.assertGreater(result["half"]["projected_net"], 0)
            self.assertLess(result["full"]["projected_net"], 0)

    def test_fees_can_turn_viable_full_size_into_skip(self):
        levels = [[99.9, 20]]
        self.assertEqual(self.decide(levels=levels)["action"], "keep")
        self.assertEqual(self.decide(levels=levels, fee=.01)["action"], "skip")

    def test_positive_but_under_risk_floor_rejects_both_sizes(self):
        result = self.decide(levels=[[99.9, 20]], loss=300, enforce=True)
        self.assertEqual(result["action"], "skip")
        for label in ("full", "half"):
            self.assertGreater(result[label]["projected_net"], 0)
            self.assertEqual(result[label]["reason"], "insufficient_reward_for_risk")
        self.assertEqual(result["half"]["required_net"], 4.5)

    def test_wide_mark_to_book_gap_counts_even_with_deep_tight_quotes(self):
        result = self.decide(levels=[[99.9, 20]], mark=103)
        self.assertEqual(result["action"], "skip")
        self.assertGreater(result["full"]["concession_bps"], 290)

    def test_incomplete_full_depth_still_allows_smaller_order(self):
        result = self.decide(levels=[[99.9, 5]])
        self.assertEqual(result["full"]["reason"], "insufficient_depth")
        self.assertEqual(result["action"], "reduce")
        self.assertEqual(self.decide(levels=[[99.9, 3]])["action"], "skip")

    def test_bad_book_does_not_register_a_rejection(self):
        self.assertEqual(self.decide(stamp=1)["action"], "unknown")
        for levels in ([[99.9, 0]], [[99.9, 1], [100, 20]], [[99.9, "nan"]]):
            self.assertEqual(self.decide(levels=levels)["reason"], "invalid_book")

    def test_compares_only_covered_fills_and_scales_realized_net(self):
        rows = []
        for pnl, action, fraction in ((10, "keep", 1), (-20, "reduce", .5), (-100, "skip", 0),
                                      (-40, "unknown", 0)):
            paper = dict(decision_ms=START.timestamp()*1000, exit_depth=dict(
                action=action, paper_qty=10*fraction, full_qty=10))
            rows.append(SimpleNamespace(signal=dict(paper_entry=paper), pnl=pnl,
                                        closed_at=START+timedelta(hours=1)))
        result = compare_depth(rows, START, END, END)
        self.assertEqual(result["matched_control"]["net"], -110)
        self.assertEqual(result["full_or_skip"]["net"], 10)
        self.assertEqual(result["resize_or_skip"]["net"], 0)
        self.assertEqual(result["decisions"]["unknown"], 1)
