import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

from app.bot.risk_exits import first_trailing_exit
from app.bot.engine import Engine
from app.bot.paper_comparison import START, END, compare


def trade(minute, user=1, lock=3, close=None, reason=None):
    decision = START + timedelta(minutes=minute)
    return SimpleNamespace(
        user_id=user, symbol="BTCUSDT", pnl=-10 if reason else 1,
        closed_at=START + timedelta(minutes=close if close is not None else minute+1),
        exit_reason=reason, signal={"paper_entry": {
            "decision_ms": decision.timestamp()*1000, "trail_enabled": True,
            "planned_loss": 100, "planned_lock": lock}})


class PaperTests(unittest.TestCase):
    def test_cooldown_only_after_known_exit_and_for_same_account(self):
        rows = [trade(0, close=5, reason="stop_loss"), trade(4), trade(6),
                trade(6, user=2), trade(35)]
        result = compare(rows, START, END, END)
        self.assertEqual(result["control"]["fills"], 5)
        self.assertEqual(result["cooldown"]["fills"], 4)

    def test_floor_boundary(self):
        result = compare([trade(1, lock=2.99), trade(2)], START, END, END)
        self.assertEqual(result["profit_floor"]["fills"], 1)
        self.assertEqual(result["profit_floor"]["net"], 1)

    def test_trailing_profit_at_first_retracement_after_all_costs(self):
        for side, activation, trigger in [("Buy", 102, 101), ("Sell", 98, 99)]:
            with self.subTest(side=side):
                result = first_trailing_exit(side, 100, 2, .001,
                    {"execution_percent": .15, "buffer_percent": .02},
                    {"activation": activation, "distance": 1})
                self.assertEqual(result["first_trigger"], trigger)
                self.assertAlmostEqual(result["planned_lock"], 2 - .002*(100+trigger) - .30 - .04)

    def test_missing_book_still_records_close(self):
        client = Mock()
        client.entry_quote.side_effect = TimeoutError()
        client.close_market.return_value = "close-id"
        position = SimpleNamespace(symbol="BTCUSDT", signal={"trailing": {"trigger": 101}})
        db = Mock()
        Engine(client=client).close_with_quote(db, position, 100, ("key", "secret"))
        db.commit.assert_called_once()
        self.assertEqual(position.signal["close_order_id"], "close-id")
        self.assertEqual(position.signal["exit_observation"]["mark"], 100)
        self.assertEqual(position.status, "closing")
