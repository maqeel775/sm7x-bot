"""1h pool (8 Dec 2026): the trend and breakout rules on closed 1h candles, 1 + 1 slots of their own."""
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from app.bot import donchian, telegram, trend
from app.bot.engine import DONCHIAN, DONCHIAN_1H, HOURLY_TF, TREND, TREND_1H, Engine
from app.config import settings
from app.routers.bot import _activity, _trade
from tests.test_donchian_strategy import channel
from tests.test_trend_strategy import RULES, walk

AT = datetime(2026, 12, 8, 9, 4, tzinfo=timezone.utc)  # 4 minutes after the 08:00-09:00 candle closed
H8 = int(datetime(2026, 12, 8, 8, tzinfo=timezone.utc).timestamp() * 1000)
DOWN = {'side': 'Sell', 'close': 47585., 'ema': 50954., 'period': 50, 'candle_start': 0}


class HourlyPoolTests(unittest.TestCase):
    def setUp(self):
        cap = patch('app.bot.engine.subscriptions.balance_cap', return_value=None); cap.start(); self.addCleanup(cap.stop)  # no plan limit
        self.client = Mock()
        self.client.taker_fee_rate.return_value = .00055
        self.client.trading_balance.return_value = (10_000., 10_000.)
        self.client.open_positions.return_value = []
        self.client.entry_executions.return_value = []
        self.client.open_market.return_value = 'order-1'
        self.engine = Engine(client=self.client, tg=Mock(), clock=lambda: AT.timestamp())
        self.engine.tg.opened_text.return_value = 'opened'
        self.engine.instrument_rules = RULES
        self.engine.keys = Mock(return_value=(SimpleNamespace(exchange_name='Bybit'), 'k', 's'))
        self.bot = SimpleNamespace(user_id=1, status='running', close_positions=False, last_error=None)
        self.patches = [patch('app.exchanges.bybit._site', return_value='demo trading'),
                        patch.object(settings, 'bot_margin_mode', 'isolated'),
                        patch.object(settings, 'bot_hourly_enabled', True),
                        patch.object(settings, 'bot_hourly_trend_max_positions', 1),
                        patch.object(settings, 'bot_hourly_donchian_max_positions', 1)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def db(self, tracked=()):
        db = Mock()
        db.scalars.return_value.all.return_value = list(tracked)
        return db

    def opened(self, db):
        return [c.args[0] for c in db.add.call_args_list
                if getattr(c.args[0], 'symbol', None) and getattr(c.args[0], 'kind', None) is None]

    def test_specs_have_their_own_strategy_and_slots(self):
        self.assertEqual((TREND_1H.strategy, DONCHIAN_1H.strategy), ('trend_supertrend_1h', 'donchian_1h'))
        self.assertEqual((TREND_1H.max_positions, DONCHIAN_1H.max_positions), (1, 1))
        self.assertTrue(TREND_1H.enabled)
        for s in (TREND_1H.strategy, DONCHIAN_1H.strategy):
            self.assertIn(s, trend.FOUR_HOUR_STRATEGIES)  # managed like 4h trades: stop, +2%, breakeven

    def test_cycle_scans_the_closed_hour_and_opens_trend_then_breakout(self):
        self.engine.scan_trend = Mock(return_value={TREND_1H.strategy: {'A': 1}, DONCHIAN_1H.strategy: {'B': 2},
                                                    trend.MARKET_KEY: DOWN})
        self.engine.trend_exits = Mock()
        self.engine.open_trend_trades = Mock(return_value=None)
        self.engine.trend_cycle(self.db(), [self.bot], HOURLY_TF)
        args = self.engine.scan_trend.call_args.args
        self.assertEqual((args[1], args[3]), (H8, HOURLY_TF))
        calls = [(c.args[2], c.args[3], c.args[5]) for c in self.engine.open_trend_trades.call_args_list]
        self.assertEqual(calls, [({'A': 1}, TREND_1H, DOWN), ({'B': 2}, DONCHIAN_1H, DOWN)])
        self.assertEqual(self.engine.cycles['1h'].last_candle, H8)
        self.assertIsNone(self.engine.last_trend_candle)  # the 4h pool keeps its own state

    def test_no_hourly_entry_after_ten_minutes(self):
        self.engine.clock = lambda: (AT + timedelta(minutes=8)).timestamp()  # 12 min after the close
        self.engine.scan_trend = Mock(return_value={})
        self.engine.trend_exits = Mock()
        self.engine.open_trend_trades = Mock()
        self.engine.trend_cycle(self.db(), [self.bot], HOURLY_TF)
        self.engine.trend_exits.assert_called_once()
        self.engine.open_trend_trades.assert_not_called()

    def test_scan_reads_1h_candles_and_btc_4h_side(self):
        rows = walk(400)
        hourly = [[r[0] - rows[-1][0] + H8, *r[1:], 1.] for r in rows]
        four = self.engine.closed_trend_candle()
        four_rows = [[r[0] - rows[-1][0] + four, *r[1:], 1.] for r in rows]
        self.client.candles.side_effect = lambda symbol, interval, *a: four_rows if interval == '240' else hourly
        db = Mock()
        with patch.object(self.engine, 'refresh_market'), patch('app.bot.engine.time.sleep'), \
                patch.object(settings, 'bot_market_filter_ema', 50):
            found = self.engine.scan_trend(db, H8, frozenset(), HOURLY_TF)
        self.assertEqual(set(found[TREND_1H.strategy]), {'BTCUSDT', 'ETHUSDT'})
        self.assertEqual(set(found[DONCHIAN_1H.strategy]), {'BTCUSDT', 'ETHUSDT'})
        self.assertNotIn(trend.STRATEGY, found)
        intervals = {c.args[1] for c in self.client.candles.call_args_list}
        self.assertEqual(intervals, {'60', '240'})
        self.assertEqual(found[trend.MARKET_KEY]['candle_start'], four)  # BTC read on its 4h candles
        self.assertEqual(set(found['thrust_1h']), {'BTCUSDT', 'ETHUSDT'})  # 10 Dec: momentum thrust reads the same candles
        event = db.add.call_args.args[0]
        self.assertTrue(event.message.startswith('Momentum 1h scan:'))
        self.assertIn('(strategy off: no new entries)', event.message)  # off unless BOT_THRUST_ENABLED
        self.assertEqual(event.data['candle_ms'], trend.HOUR_MS)

    def test_scan_note_shows_the_stall_allowance(self):
        rows = walk(400)
        four = self.engine.closed_trend_candle()
        four_rows = [[r[0] - rows[-1][0] + four, *r[1:], 1.] for r in rows]
        hourly = [[r[0] - rows[-1][0] + H8, *r[1:], 1.] for r in rows]
        self.client.candles.side_effect = lambda symbol, interval, *a: four_rows if interval == '240' else hourly
        for stall in (True, False):
            db = Mock()
            with patch.object(self.engine, 'refresh_market'), patch('app.bot.engine.time.sleep'), \
                    patch.object(settings, 'bot_market_filter_ema', 50), patch.object(settings, 'bot_market_filter_stall_bars', 6), \
                    patch.object(settings, 'bot_market_filter_against_max', 1), \
                    patch.object(settings, 'bot_market_filter_stall_against_max', 2), \
                    patch.object(trend, 'market_direction', return_value={**DOWN, 'stall': stall, 'stall_hours': 24}):
                self.engine.scan_trend(db, H8, frozenset(), HOURLY_TF)
            message = db.add.call_args.args[0].message
            if stall:
                self.assertTrue(message.endswith('up to 2 open against it (BTC made no new low in 24h).'), message)
            else:
                self.assertTrue(message.endswith('up to 1 open against it.'), message)

    def test_against_btc_allowance_is_per_pool(self):
        four_hour_against = SimpleNamespace(symbol='XRPUSDT', side='Buy', status='open',
                                            signal={'strategy': trend.STRATEGY, 'against_market': DOWN})
        with patch.object(settings, 'bot_market_filter_against_max', 1):
            db = self.db([four_hour_against])
            self.engine.open_trend_trades(db, self.bot, {'ETHUSDT': channel('Buy')}, DONCHIAN_1H, False, DOWN)
            self.assertEqual([(t.symbol, t.signal['strategy']) for t in self.opened(db)], [('ETHUSDT', 'donchian_1h')])
            self.assertEqual(self.opened(db)[0].signal['against_market'], DOWN)
            self.client.open_market.reset_mock()
            hourly_against = SimpleNamespace(symbol='SOLUSDT', side='Buy', status='open',
                                             signal={'strategy': trend.STRATEGY_1H, 'against_market': DOWN})
            db = self.db([hourly_against])
            self.engine.open_trend_trades(db, self.bot, {'ETHUSDT': channel('Buy')}, DONCHIAN_1H, False, DOWN)
            self.client.open_market.assert_not_called()

    def test_one_slot_each(self):
        held = SimpleNamespace(symbol='XRPUSDT', side='Sell', status='open', signal={'strategy': 'donchian_1h'})
        db = self.db([held])
        self.engine.open_trend_trades(db, self.bot, {'ETHUSDT': channel('Buy')}, DONCHIAN_1H)
        self.client.open_market.assert_not_called()
        db = self.db([held])
        self.engine.open_trend_trades(db, self.bot, {'ETHUSDT': channel('Buy')}, DONCHIAN)  # 4h slots are separate
        self.client.open_market.assert_called_once()

    def test_worker_cycle_runs_the_hourly_pool_when_on(self):
        db = MagicMock()
        db.__enter__.return_value = db
        db.scalars.return_value.all.return_value = [self.bot]
        engine = Engine(client=Mock(), tg=Mock(), clock=lambda: AT.timestamp(),
                        session_factory=Mock(return_value=db), venue_name='WEEX')
        for name in ('end_if_plan_expired', 'manage', 'daily_summary', 'retry_settlement', 'trend_cycle'):
            setattr(engine, name, Mock())
        with patch.object(settings, 'bot_trend_enabled', True), patch.object(settings, 'bot_main_enabled', False):
            engine.cycle()
        self.assertEqual([c.args[2:] for c in engine.trend_cycle.call_args_list], [(), (HOURLY_TF,)])

    def test_client_views_stay_neutral(self):
        trade = SimpleNamespace(signal={'strategy': 'donchian_1h'}, symbol='ETHUSDT', side='Buy', leverage=15,
                                margin=50., entry_price=100., stop_loss=94., take_profit=0., exchange_name='Bybit',
                                network='demo trading', qty=1.)
        text = telegram.opened_text(trade)
        self.assertIn('Exit: managed automatically', text)
        for word in ('1h', 'Breakout', 'Trend'):
            self.assertNotIn(word, text)

    def test_hourly_reviews_on_the_bot_page(self):
        events = [("Trend 1h scan: 80 coins read, 0 signal(s).", {"candle_start": H8, "candle_ms": trend.HOUR_MS, "markets": 80}),
                  ("Trend 4h scan: 80 coins read, 0 signal(s).", {"candle_start": H8 - 4 * trend.HOUR_MS, "markets": 80})]
        db = Mock()
        db.execute.return_value.all.return_value = events
        db.scalars.return_value.all.return_value = []
        out = _activity(db, 7, 'Bybit', Mock(), AT)
        self.assertEqual([r['at'].hour for r in out['reviews']], [9, 8])
        self.assertEqual(out['next_review_at'], datetime(2026, 12, 8, 10, tzinfo=timezone.utc))


if __name__ == '__main__':
    unittest.main()
