import unittest
from unittest.mock import Mock, patch
from app.bot.engine import Engine
from app.bot import telegram
from app.database import Base
from app.models import User, TelegramLink
from datetime import timedelta
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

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

    def test_only_poll_during_a_link_window_and_keep_sending_alerts(self):
        tg = Mock()
        clock = Mock(return_value=100)
        worker = Engine(tg=tg, clock=clock)
        database = create_engine('sqlite://')
        self.addCleanup(database.dispose)
        Base.metadata.create_all(database)
        with Session(database) as db:
            db.add(TelegramLink(user_id=1, link_code="expired", code_expires_at=worker.now()))
            worker.poll_telegram(db)
            tg.updates.assert_not_called()
            link = TelegramLink(user_id=2, link_code="active", code_expires_at=worker.now()+timedelta(minutes=15))
            db.add(link)
            tg.updates.return_value = [dict(update_id=12, message=dict(text="/start active", chat=dict(id=5)))]
            clock.return_value = 106
            worker.poll_telegram(db)
            self.assertEqual(link.chat_id, '5')
            self.assertIsNone(link.link_code)
            clock.return_value = 125
            worker.poll_telegram(db)
            tg.updates.assert_called_once_with(0)
            worker.notify(db, 2, "test trade alert")
            tg.send.assert_called_with('5', "test trade alert")
            db.add(User(id=2, account_id="SM7X-TEST0002", name="Ai", email="ai@example.com", password_hash="x"))
            worker.notify(db, 2, "SM7X closed SHORT BTCUSDT on Bybit")
            tg.send.assert_called_with('5', "SM7X · Ai closed SHORT BTCUSDT on Bybit")

    def test_poll_uses_short_timeout(self):
        with patch.object(telegram, '_call', return_value=[]) as call:
            telegram.updates(42)
        self.assertEqual(call.call_args.kwargs['timeout'], 3)
        self.assertEqual(call.call_args.args[1]['offset'], 42)
