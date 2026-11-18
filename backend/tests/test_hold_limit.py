"""Time exits use original entry age and do not replace exchange protection."""
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.bot.engine import Engine
from app.config import settings


class HoldLimitTests(unittest.TestCase):
    def manage_at(self, seconds, status="open", present=True):
        now = datetime(2026, 11, 18, tzinfo=timezone.utc)
        trade = SimpleNamespace(id=1, symbol="TESTUSDT", side="Sell", status=status,
                                opened_at=now-timedelta(seconds=seconds), close_checks=0,
                                stop_loss=101, signal={}, order_link_id="test")
        client = Mock()
        client.entry_executions.return_value = []
        client.open_positions.return_value = ([dict(symbol=trade.symbol, side="Sell", size=2,
                                                   unrealised_pnl=-1)] if present else [])
        engine = Engine(client=client, clock=lambda: now.timestamp())
        engine.keys = Mock(return_value=(None, "key", "secret"))
        engine.sync_fill_target = Mock()
        engine.add_trailing_stop = Mock(return_value=None)
        engine.finish = Mock()
        engine.instrument_rules = {"TESTUSDT": {"qty_step": .01}}
        db = Mock()
        db.scalars.return_value.all.return_value = [trade]
        with patch.object(settings, "bot_max_hold_minutes", 120):
            engine.manage(db, SimpleNamespace(user_id=3, status="running"))
        return engine, client, trade

    def test_before_two_hours_keeps_existing_stop_and_trailing_management(self):
        engine, client, trade = self.manage_at(7199)
        client.close_market.assert_not_called()
        engine.add_trailing_stop.assert_called_once()
        self.assertEqual(trade.stop_loss, 101)

    def test_at_or_after_two_hours_closes_even_if_position_losing(self):
        for seconds in (7200, 7500):
            with self.subTest(seconds=seconds):
                _, client, trade = self.manage_at(seconds)
                client.close_market.assert_called_once()
                self.assertEqual(client.close_market.call_args.args[2:4], ("TESTUSDT", "Sell"))
                self.assertEqual(float(client.close_market.call_args.args[4]), 2)
                self.assertEqual(trade.status, "closing")
                self.assertEqual(trade.exit_reason, "time_limit")
                self.assertEqual(trade.stop_loss, 101)

    def test_already_closing_does_not_submit_duplicate_exit(self):
        _, client, _ = self.manage_at(7500, status="closing")
        client.close_market.assert_not_called()

    def test_exchange_closed_position_is_reconciled_without_another_order(self):
        engine, client, _ = self.manage_at(7500, present=False)
        client.close_market.assert_not_called()
        engine.finish.assert_called_once()


if __name__ == "__main__":
    unittest.main()
