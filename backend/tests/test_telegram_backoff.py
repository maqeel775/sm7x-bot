import unittest
from unittest.mock import Mock, patch
from app.bot.engine import Engine
from app.bot import telegram

class PollTests(unittest.TestCase):
    def test_outage_backoff_and_recovery(self):
        tg = Mock()
        tg.updates.side_effect = [telegram.TelegramError('502'), telegram.TelegramError('timeout'), []]
        clock = Mock(return_value=100)
        engine = Engine(tg=tg, clock=clock)
        db = Mock()
        engine.poll_telegram(db)
        self.assertEqual(engine.telegram_poll_after, 115)
        engine.poll_telegram(db)
        self.assertEqual(tg.updates.call_count, 1)
        clock.return_value = 115
        engine.poll_telegram(db)
        self.assertEqual(engine.telegram_poll_after, 145)
        clock.return_value = 145
        engine.poll_telegram(db)
        self.assertEqual(engine.telegram_poll_failures, 0)
        self.assertEqual(engine.telegram_poll_after, 160)
        self.assertEqual(db.add.call_count, 2) # outage and recovery, no repeated spam

    def test_poll_uses_short_timeout(self):
        with patch.object(telegram, '_call', return_value=[]) as call:
            telegram.updates(42)
        self.assertEqual(call.call_args.kwargs['timeout'], 3)
        self.assertEqual(call.call_args.args[1]['offset'], 42)
