import unittest
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine, event, select, func
from sqlalchemy.orm import Session

from app.database import Base
from app.models import BotTrade, ExchangeConnection
from app.bot.statistics import daily_stats, day_bounds
from app.routers.bot import daily_trade_history
from app.routers.exchanges import exchange_summary


class DailyStatsTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        # SQLite fixtures store UTC timestamps; emulate PostgreSQL's explicit UTC bucket.
        event.listen(self.engine, 'connect', lambda connection, _: connection.create_function('timezone', 2, lambda zone, stamp: stamp))
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)
        self.start = datetime(2026, 11, 18, tzinfo=timezone.utc)
        self.user = SimpleNamespace(id=1)

    def trade(self, opened, closed=None, pnl=None, user_id=1):
        n = len(self.db.new) + (self.db.scalar(select(func.count()).select_from(BotTrade)) or 0)
        t = BotTrade(user_id=user_id, exchange_name='Bybit', network='testnet', symbol='BTCUSDT',
                     side='Buy', qty=1, leverage=5, margin=20, entry_price=100,
                     take_profit=103, stop_loss=99, status='closed' if closed else 'open',
                     order_link_id=f'test-{n}', opened_at=opened, closed_at=closed, pnl=pnl, signal={})
        self.db.add(t)
        self.db.flush()
        return t

    def test_utc_boundary_does_not_follow_pakistan_midnight(self):
        before = datetime(2026, 11, 18, 4, 59, 59, tzinfo=ZoneInfo('Asia/Karachi'))
        after = before + timedelta(seconds=1)
        self.assertEqual(day_bounds(now=before)[0].date(), date(2026, 11, 17))
        self.assertEqual(day_bounds(now=after)[0], self.start)

    def test_cross_midnight_trade_counts_entry_once_and_pnl_on_close_day(self):
        self.trade(self.start-timedelta(minutes=10), self.start+timedelta(minutes=5), 2)
        carried = self.trade(self.start-timedelta(hours=2))
        yesterday = daily_stats(self.db, 1, date(2026, 11, 17))
        today = daily_stats(self.db, 1, date(2026, 11, 18))
        self.assertEqual((yesterday['trades'], yesterday['closed'], yesterday['pnl']), (2, 0, 0))
        self.assertEqual((today['trades'], today['closed'], today['pnl']), (0, 1, 2))
        self.assertEqual(carried.status, 'open')

    def test_exact_midnight_belongs_to_new_day_and_unknown_pnl_is_visible(self):
        self.trade(self.start-timedelta(hours=1), self.start-timedelta(microseconds=1), -3)
        self.trade(self.start-timedelta(minutes=2), self.start, 4)
        self.trade(self.start, self.start+timedelta(minutes=1), None)
        self.trade(self.start, self.start+timedelta(minutes=2), 500, user_id=2)
        prior = daily_stats(self.db, 1, self.start.date()-timedelta(days=1))
        today = daily_stats(self.db, 1, self.start.date())
        self.assertEqual(prior['pnl'], -3)
        self.assertEqual((today['closed'], today['pnl'], today['pending_pnl']), (2, 4, 1))
        self.assertEqual(today['win_rate'], 100)
        tomorrow = daily_stats(self.db, 1, self.start.date()+timedelta(days=1))
        self.assertEqual((tomorrow['trades'], tomorrow['closed'], tomorrow['pnl']), (0, 0, 0))
        self.assertEqual(self.db.scalar(select(func.count()).select_from(BotTrade)), 4)

    def test_history_is_paginated_but_totals_include_every_trade(self):
        for i in range(205):
            self.trade(self.start-timedelta(days=1), self.start-timedelta(hours=1)+timedelta(seconds=i), 1)
        self.trade(self.start-timedelta(days=1))
        with patch('app.routers.bot._today_start', return_value=self.start):
            first = daily_trade_history(date(2026,11,17), 100, 0, self.user, self.db)
            last = daily_trade_history(date(2026,11,17), 100, 200, self.user, self.db)
        self.assertEqual(first['stats']['pnl'], 205)
        self.assertEqual(len(first['trades']), 100)
        self.assertEqual(len(last['trades']), 5)
        self.assertTrue(first['has_more'])
        self.assertFalse(last['has_more'])
        self.assertEqual(first['days'], [dict(day='2026-11-17', closed=205, pnl=205)])
        self.assertEqual(len(first['open_trades']), 1)

    def test_overview_ignores_browser_midnight_parameter(self):
        self.db.add(ExchangeConnection(id=1, user_id=1, exchange_name='Bybit', api_key_hint='test',
                    api_key_encrypted='fixture', api_secret_encrypted='fixture', verified_at=self.start))
        self.db.flush()
        self.trade(self.start-timedelta(hours=2), self.start-timedelta(hours=1), -20)
        self.trade(self.start, self.start+timedelta(minutes=1), 3)
        client = Mock()
        client.account_summary.return_value = dict(positions=[])
        with patch('app.routers.exchanges.CLIENTS', {'Bybit':client}), patch('app.routers.exchanges.decrypt', return_value='fixture'), \
             patch('app.routers.exchanges.day_bounds', return_value=(self.start,self.start+timedelta(days=1))), \
             patch('app.bot.statistics.day_bounds', return_value=(self.start,self.start+timedelta(days=1))):
            result = exchange_summary(1, int((self.start-timedelta(hours=5)).timestamp()*1000), self.user, self.db)
        self.assertEqual(result['profit_today'], 3)
        self.assertEqual(result['trades_today'], 1)
        self.assertEqual(client.account_summary.call_args.args[2], int(self.start.timestamp()*1000))


if __name__ == '__main__':
    unittest.main()
