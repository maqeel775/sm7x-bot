import unittest
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine, event, select, func
from sqlalchemy.orm import Session

from app.database import Base
from app.models import BotTrade, ExchangeConnection
from app.bot.statistics import daily_stats, day_bounds, report_bounds
from app.routers.bot import daily_trade_history, trade_report, position_chart, _closed_candles
from fastapi import HTTPException
from app.routers.exchanges import exchange_summary


class DailyStatsTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(_closed_candles.cache_clear)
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

    @patch('app.exchanges.bybit.chart_candles', return_value=[{'close': 100}])
    def test_chart_follows_latest_open_then_last_close_for_signed_in_user(self, candles):
        self.trade(self.start, user_id=2)
        self.assertIsNone(position_chart('15', self.user, self.db)['trade'])
        first = self.trade(self.start)
        newer = self.trade(self.start + timedelta(minutes=1))
        self.assertEqual(position_chart('15', self.user, self.db)['trade']['id'], newer.id)
        newer.status, newer.closed_at = 'closed', self.start + timedelta(minutes=2)
        self.assertEqual(position_chart('15', self.user, self.db)['trade']['id'], first.id)
        first.status, first.closed_at = 'closed', self.start + timedelta(minutes=3)
        pending = self.trade(self.start + timedelta(minutes=4))
        pending.status = 'pending'
        self.assertEqual(position_chart('15', self.user, self.db)['trade']['id'], first.id)
        self.assertEqual(candles.call_args.args[2], int((self.start.timestamp() + 180) * 1000))

    @patch('app.exchanges.bybit.chart_trigger')
    @patch('app.exchanges.bybit.chart_candles', return_value=[{'close': 100}])
    def test_completed_chart_snapshot_and_new_position(self, candles, trigger):
        trade = self.trade(self.start, self.start + timedelta(minutes=2), 3)
        trade.signal = {'trailing': {'distance': 1}}
        first = position_chart('15', self.user, self.db)
        self.assertTrue(first['candles'])
        self.assertEqual(position_chart('15', self.user, self.db), first)
        trade.pnl = 2.5
        same = position_chart('15', self.user, self.db, first['snapshot'])
        self.assertNotIn('candles', same)
        self.assertEqual(same['trade']['pnl'], 2.5)
        candles.assert_called_once()
        self.assertNotEqual(position_chart('5', self.user, self.db, first['snapshot'])['snapshot'], first['snapshot'])
        trigger.assert_not_called()
        new = self.trade(self.start + timedelta(minutes=5))
        live = position_chart('15', self.user, self.db, first['snapshot'])
        self.assertEqual(live['trade']['id'], new.id)
        self.assertTrue(live['candles'])
        self.assertIsNone(candles.call_args.args[2])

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
        estimated = self.trade(self.start-timedelta(minutes=2), self.start, 4)
        estimated.signal = {"settlement": {"funding_estimated": True}}
        self.trade(self.start, self.start+timedelta(minutes=1), None)
        self.trade(self.start, self.start+timedelta(minutes=2), 500, user_id=2)
        prior = daily_stats(self.db, 1, self.start.date()-timedelta(days=1))
        today = daily_stats(self.db, 1, self.start.date())
        self.assertEqual(prior['pnl'], -3)
        self.assertEqual((prior['estimated_funding_trades'], today['estimated_funding_trades']), (0, 1))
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

    def test_report_presets_follow_utc_calendar_boundaries(self):
        cases = [
            ('yesterday', date(2026, 1, 1), '2025-12-31', '2026-01-01'),
            ('week', date(2026, 11, 18), '2026-11-16', '2026-11-19'),
            ('week', date(2026, 11, 16), '2026-11-16', '2026-11-17'),
            ('last_week', date(2026, 12, 14), '2026-12-07', '2026-12-14'),  # Monday: the whole previous week
            ('last_week', date(2026, 12, 13), '2026-11-30', '2026-12-07'),  # Sunday: the week before this one
            ('last_week', date(2026, 1, 2), '2025-12-22', '2025-12-29'),  # across the new year
            ('last_month', date(2026, 1, 10), '2025-12-01', '2026-01-01'),
            ('last_month', date(2024, 3, 15), '2024-02-01', '2024-03-01'),
        ]
        for preset, today, first, end in cases:
            with self.subTest(preset=preset, today=today):
                bounds = report_bounds(preset, today)
                self.assertEqual(tuple(x.date().isoformat() for x in bounds), (first, end))
                self.assertTrue(all(x.tzinfo == timezone.utc for x in bounds))

    def test_report_custom_range_includes_entire_end_date(self):
        first = self.start - timedelta(days=2)
        self.trade(first-timedelta(hours=1), first-timedelta(microseconds=1), 999)
        a = self.trade(first-timedelta(hours=1), first, 3)
        b = self.trade(first, self.start-timedelta(microseconds=1), -2)
        self.trade(first, self.start, 999)
        self.trade(first, first+timedelta(hours=1), 999, user_id=2)
        carried = self.trade(first-timedelta(days=1))
        with patch('app.routers.bot._today_start', return_value=self.start):
            report = trade_report('custom', first.date(), date(2026,11,17), 25, 0, self.user, self.db)
        self.assertEqual({t['id'] for t in report['trades']}, {a.id, b.id})
        self.assertEqual(report['stats']['pnl'], 1)
        self.assertEqual(report['stats']['win_rate'], 50)
        self.assertEqual(report['stats']['date_to'], '2026-11-17')
        self.assertEqual([t['id'] for t in report['open_trades']], [carried.id])

    def test_week_report_totals_cover_all_pages_and_dates(self):
        for i in range(30):
            stamp = self.start-timedelta(days=i % 3)+timedelta(minutes=i)
            self.trade(stamp, stamp+timedelta(seconds=1), 1)
        with patch('app.routers.bot._today_start', return_value=self.start):
            first = trade_report('week', None, None, 25, 0, self.user, self.db)
            last = trade_report('week', None, None, 25, 25, self.user, self.db)
        self.assertEqual((first['stats']['closed'], first['stats']['pnl']), (30, 30))
        self.assertEqual((len(first['trades']), len(last['trades'])), (25, 5))
        self.assertTrue(first['has_more'])
        self.assertFalse(last['has_more'])
        self.assertFalse({t['id'] for t in first['trades']} & {t['id'] for t in last['trades']})

    def test_report_rejects_invalid_dates_and_periods(self):
        cases = [('unknown', None, None), ('custom', None, None),
                 ('custom', date(2026,11,18), date(2026,11,17)),
                 ('custom', date(2026,11,18), date(2026,11,19))]
        with patch('app.routers.bot._today_start', return_value=self.start):
            for preset, first, last in cases:
                with self.subTest(preset=preset, first=first, last=last):
                    with self.assertRaises(HTTPException) as caught:
                        trade_report(preset, first, last, 25, 0, self.user, self.db)
                    self.assertEqual(caught.exception.status_code, 400)

    def test_empty_previous_month_has_zero_totals(self):
        self.trade(self.start, self.start+timedelta(minutes=1), 5)
        with patch('app.routers.bot._today_start', return_value=self.start):
            report = trade_report('last_month', None, None, 25, 0, self.user, self.db)
        self.assertEqual((report['stats']['closed'], report['stats']['pnl']), (0, 0))
        self.assertIsNone(report['stats']['win_rate'])
        self.assertEqual(report['trades'], [])


if __name__ == '__main__':
    unittest.main()


class HalfBookingStatsTests(DailyStatsTests):
    """A trend half close counts on its booking day; the final P&L keeps only the rest."""

    def half(self, opened, booked, closed=None, pnl=None, half=30.):
        t = self.trade(opened, closed, pnl)
        t.signal = {'strategy': 'trend_supertrend_4h', 'trend': {'half_pnl': half, 'half_booked_at': booked.isoformat()}}
        self.db.flush()
        return t

    def test_open_trade_half_counts_today(self):
        self.half(self.start + timedelta(hours=1), self.start + timedelta(hours=2))
        stats = daily_stats(self.db, 1, self.start.date())
        self.assertEqual((stats['pnl'], stats['profit'], stats['booked_open'], stats['closed']), (30., 30., 30., 1))

    def test_half_booked_earlier_is_not_counted_twice(self):
        day1, day2 = self.start, self.start + timedelta(days=1)
        self.half(day1 + timedelta(hours=1), day1 + timedelta(hours=2), day2 + timedelta(hours=5), pnl=50.)
        self.assertEqual(daily_stats(self.db, 1, day1.date())['pnl'], 30.)
        self.assertEqual(daily_stats(self.db, 1, day2.date())['pnl'], 20.)

    def test_same_day_close_counts_final_pnl_once(self):
        self.half(self.start + timedelta(hours=1), self.start + timedelta(hours=2), self.start + timedelta(hours=5), pnl=50.)
        stats = daily_stats(self.db, 1, self.start.date())
        self.assertEqual((stats['pnl'], stats['booked_open']), (50., 0.))

    def test_report_lists_half_as_its_own_row_and_rest_on_close(self):
        t = self.half(self.start + timedelta(hours=1), self.start + timedelta(hours=2), half=30.)
        t.signal['trend'].update(half_qty=.5, half_exit_price=104.)
        t.signal = dict(t.signal)
        self.db.flush()
        with patch('app.routers.bot.connected_name', return_value=None), \
                patch('app.routers.bot._today_start', return_value=self.start + timedelta(days=1)):
            report = trade_report('custom', self.start.date(), self.start.date(), 25, 0, self.user, self.db)
        self.assertEqual([(r['exit_reason'], r['pnl'], r['qty']) for r in report['trades']], [('half_profit', 30., .5)])
        self.assertEqual((report['stats']['closed'], report['stats']['wins'], report['stats']['pnl']), (1, 1, 30.))
        self.assertFalse(report['has_more'])
        t.status, t.closed_at, t.pnl, t.exit_price = 'closed', self.start + timedelta(hours=5), 50., 103.
        self.db.flush()
        with patch('app.routers.bot.connected_name', return_value=None), \
                patch('app.routers.bot._today_start', return_value=self.start + timedelta(days=1)):
            report = trade_report('custom', self.start.date(), self.start.date(), 25, 0, self.user, self.db)
        rows = [(r['part'], r['pnl'], r['qty']) for r in report['trades']]
        self.assertEqual(rows, [('rest', 20., .5), ('half', 30., .5)])
        self.assertAlmostEqual(report['trades'][0]['exit_price'], 102.)
        self.assertEqual((report['stats']['closed'], report['stats']['pnl']), (2, 50.))
