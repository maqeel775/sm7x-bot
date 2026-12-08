"""Third strategy: 4h Donchian 55/20 breakout, run by the trend (4h) machinery with its own slots."""
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.bot import donchian, exit_reasons, telegram, trend
from app.bot.engine import DONCHIAN, TREND, Engine
from app.config import settings
from tests.test_trend_strategy import NOW, RULES, reading as trend_reading, walk


def channel(side='Buy', close=110., atr=2.):
    """A reading that breaks out on `side` (EMA200 at 100, 55-bar range 95-105, 20-bar range 98-104)."""
    close = close if side == 'Buy' else 200 - close
    return donchian.Reading(0, close, 100., atr, 105., 95., 104., 98.)


class SignalTests(unittest.TestCase):
    def test_matches_the_backtested_rules(self):
        rows = walk(700, seed=3)
        highs, lows, closes = [r[2] for r in rows], [r[3] for r in rows], [r[4] for r in rows]
        e200 = trend.ema(closes, 200)
        checked = signals = 0
        for i in range(trend.MIN_BARS, len(rows)):
            got = donchian.read(rows[:i + 1])
            hi55, lo55 = max(highs[i - 55:i]), min(lows[i - 55:i])
            hi20, lo20 = max(highs[i - 20:i]), min(lows[i - 20:i])
            want = ('Buy' if closes[i] > hi55 and closes[i] > e200[i] else
                    'Sell' if closes[i] < lo55 and closes[i] < e200[i] else None)
            self.assertEqual(got.entry_side, want, i)
            self.assertEqual(got.exit_due('Buy'), closes[i] < lo20)
            self.assertEqual(got.exit_due('Sell'), closes[i] > hi20)
            checked += 1
            signals += want is not None
        self.assertGreater(signals, 5)
        self.assertEqual(checked, len(rows) - trend.MIN_BARS)

    def test_needs_the_ema200_side(self):
        self.assertEqual(donchian.Reading(0, 106., 120., 2., 105., 95., 104., 98.).entry_side, None)
        self.assertEqual(channel('Buy').entry_side, 'Buy')
        self.assertEqual(channel('Sell').entry_side, 'Sell')
        self.assertIsNone(donchian.read(walk(100)))


class EngineTests(unittest.TestCase):
    def setUp(self):
        cap = patch('app.bot.engine.subscriptions.balance_cap', return_value=None); cap.start(); self.addCleanup(cap.stop)  # no plan limit
        self.client = Mock()
        self.client.taker_fee_rate.return_value = .00055
        self.client.trading_balance.return_value = (10_000., 10_000.)
        self.client.open_positions.return_value = []
        self.client.entry_executions.return_value = []
        self.client.open_market.return_value = 'order-1'
        self.engine = Engine(client=self.client, tg=Mock(), clock=lambda: NOW.timestamp())
        self.engine.tg.opened_text.return_value = 'opened'
        self.engine.instrument_rules = RULES
        self.engine.keys = Mock(return_value=(SimpleNamespace(exchange_name='Bybit'), 'k', 's'))
        self.bot = SimpleNamespace(user_id=1, status='running', close_positions=False, last_error=None)
        self.patches = [patch('app.exchanges.bybit._site', return_value='demo trading'),
                        patch.object(settings, 'bot_margin_mode', 'isolated'),
                        patch.object(settings, 'bot_donchian_max_positions', 4),
                        patch.object(settings, 'bot_trend_max_positions', 4)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def db(self, tracked=()):
        db = Mock()
        db.scalars.return_value.all.return_value = list(tracked)
        return db

    def test_opens_a_breakout_trade_with_the_trend_stop_and_sizing(self):
        db = self.db()
        self.engine.open_trend_trades(db, self.bot, {'ETHUSDT': channel()}, DONCHIAN)
        args = self.client.open_market.call_args.args
        self.assertEqual(args[2:4], ('ETHUSDT', 'Buy'))
        self.assertEqual(args[6], '106.00')  # 2 ATR below the 110 close
        trade = next(c.args[0] for c in db.add.call_args_list if hasattr(c.args[0], 'signal'))
        self.assertEqual(trade.signal['strategy'], donchian.STRATEGY)
        self.assertTrue(trend.is_trend(trade))
        self.assertEqual(trade.signal['reading']['entry_high'], 105.)
        self.assertIn('one_r', trade.signal['trend'])

    def test_own_four_slots_beside_trend(self):
        trend_trades = [SimpleNamespace(symbol=f'T{i}', status='open', signal={'strategy': trend.STRATEGY})
                        for i in range(4)]
        self.engine.open_trend_trades(self.db(trend_trades), self.bot, {'ETHUSDT': channel()}, DONCHIAN)
        self.client.open_market.assert_called_once()
        self.client.open_market.reset_mock()
        breakout_trades = [SimpleNamespace(symbol=f'D{i}', status='open', signal={'strategy': donchian.STRATEGY})
                           for i in range(4)]
        db = self.db(breakout_trades)
        self.engine.open_trend_trades(db, self.bot, {'ETHUSDT': channel()}, DONCHIAN)
        self.client.open_market.assert_not_called()
        self.assertEqual(db.add.call_args.args[0].data['reason'], 'slots_full')
        self.assertEqual(db.add.call_args.args[0].data['strategy'], donchian.STRATEGY)
        # four breakout trades leave the trend slots free
        self.engine.open_trend_trades(self.db(breakout_trades), self.bot, {'ETHUSDT': trend_reading()}, TREND)
        self.client.open_market.assert_called_once()

    def test_skips_a_coin_the_trend_strategy_holds(self):
        held = [SimpleNamespace(symbol='ETHUSDT', status='open', signal={'strategy': trend.STRATEGY})]
        self.engine.open_trend_trades(self.db(held), self.bot, {'ETHUSDT': channel()}, DONCHIAN)
        self.client.open_market.assert_not_called()

    def breakout_trade(self):
        plan = trend.plan('Buy', 100., 2., .00055)
        return SimpleNamespace(id=9, symbol='BTCUSDT', side='Buy', status='open', qty=5., leverage=10,
                               entry_price=100., stop_loss=96., take_profit=0., close_checks=0, exit_reason=None,
                               order_link_id='x', opened_at=NOW - timedelta(days=1),
                               signal={'strategy': donchian.STRATEGY, 'atr': 2., 'taker_fee_rate': .00055,
                                       'trend': {**plan, 'armed': False, 'fill': 100.}})

    def test_exits_on_its_own_channel_not_on_a_supertrend_flip(self):
        self.client.open_positions.return_value = [dict(symbol='BTCUSDT', side='Buy', size=5., mark_price=99.)]
        trade = self.breakout_trade()
        flip = trend.Reading(0, 97., -1, 1, 90., 2.)
        holding = donchian.Reading(0, 99., 90., 2., 105., 95., 104., 98.)  # close 99 > 20-bar low 98
        self.engine.trend_exits(self.db([trade]), self.bot,
                                {trend.STRATEGY: {'BTCUSDT': flip}, donchian.STRATEGY: {'BTCUSDT': holding}})
        self.assertEqual(trade.status, 'open')
        broken = donchian.Reading(0, 97.5, 90., 2., 105., 95., 104., 98.)
        self.engine.trend_exits(self.db([trade]), self.bot, {donchian.STRATEGY: {'BTCUSDT': broken}})
        self.assertEqual((trade.status, trade.exit_reason), ('closing', 'trend_flip'))
        self.assertEqual(trade.signal['exit_reading']['exit_low'], 98.)

    def test_breakeven_after_one_r_like_trend(self):
        trade = self.breakout_trade()
        position = dict(symbol='BTCUSDT', side='Buy', size=5., entry_price=100., mark_price=104.5)
        self.client.open_positions.return_value = [position]
        with patch.object(settings, 'bot_trend_half_profit_percent', 0.):
            self.engine.manage(self.db([trade]), self.bot)
            self.assertTrue(trade.signal['trend']['armed'])
            self.client.open_positions.return_value = [dict(position, mark_price=100.1)]
            self.engine.manage(self.db([trade]), self.bot)
        self.assertEqual((trade.status, trade.exit_reason), ('closing', 'breakeven_stop'))

    def test_cycle_opens_trend_first_then_breakout_when_both_are_on(self):
        bot = SimpleNamespace(user_id=1, status='running')
        db = self.db()
        at = datetime(2026, 11, 25, 8, 5, tzinfo=timezone.utc)
        self.engine.clock = lambda: at.timestamp()
        self.engine.scan_trend = Mock(return_value={trend.STRATEGY: {'A': 1}, donchian.STRATEGY: {'B': 2}})
        self.engine.trend_exits = Mock()
        self.engine.open_trend_trades = Mock()
        with patch.object(settings, 'bot_trend_enabled', True), patch.object(settings, 'bot_donchian_enabled', True):
            self.engine.trend_cycle(db, [bot])
        calls = [(c.args[2], c.args[3]) for c in self.engine.open_trend_trades.call_args_list]
        self.assertEqual(calls, [({'A': 1}, TREND), ({'B': 2}, DONCHIAN)])
        self.engine.open_trend_trades.reset_mock()
        self.engine.last_trend_candle = None
        with patch.object(settings, 'bot_trend_enabled', True), patch.object(settings, 'bot_donchian_enabled', False):
            self.engine.trend_cycle(db, [bot])
        self.assertEqual(self.engine.open_trend_trades.call_count, 1)

    def test_market_filter_skips_entries_against_btc_without_using_a_slot(self):
        """3-4 Dec: longs opened while BTC was far below its EMA50. Both ways: only BTC's side is taken."""
        down = {'side': 'Sell', 'close': 50587.5, 'ema': 58384., 'period': 50, 'candle_start': 0}
        db = self.db()
        readings = {'ETHUSDT': channel('Buy'), 'BTCUSDT': channel('Sell')}
        with patch.object(settings, 'bot_donchian_max_positions', 1):
            self.engine.open_trend_trades(db, self.bot, readings, DONCHIAN, False, down)
        reasons = [c.args[0].data.get('reason') for c in db.add.call_args_list if getattr(c.args[0], 'kind', '') == 'signal_skipped']
        self.assertEqual(reasons, ['against_market'])  # ETH long skipped; the BTC short still got the one slot
        opened = [c.args[0] for c in db.add.call_args_list if getattr(c.args[0], 'symbol', None) and getattr(c.args[0], 'kind', None) is None]
        self.assertEqual([t.symbol for t in opened], ['BTCUSDT'])
        self.assertEqual([t.side for t in opened], ['Sell'])

    def test_one_entry_against_btc_is_allowed_when_configured(self):
        """7 Dec, owner's choice: with BOT_MARKET_FILTER_AGAINST_MAX=1 one long opens while BTC is below
        its EMA50; the second waits, and the open one is marked so later scans count it."""
        down = {'side': 'Sell', 'close': 47570., 'ema': 51731., 'period': 50, 'candle_start': 0}
        db = self.db()
        readings = {'ETHUSDT': channel('Buy'), 'SOLUSDT': channel('Buy'), 'BTCUSDT': channel('Sell')}
        with patch.object(settings, 'bot_market_filter_against_max', 1), \
                patch.dict(donchian.PRIORITY, {'ETHUSDT': 0, 'SOLUSDT': 1, 'BTCUSDT': 2}), \
                patch.object(donchian, 'SYMBOLS', ('ETHUSDT', 'SOLUSDT', 'BTCUSDT')):
            self.engine.open_trend_trades(db, self.bot, readings, DONCHIAN, False, down)
        opened = [c.args[0] for c in db.add.call_args_list if getattr(c.args[0], 'symbol', None) and getattr(c.args[0], 'kind', None) is None]
        self.assertEqual([(t.symbol, t.side) for t in opened], [('ETHUSDT', 'Buy'), ('BTCUSDT', 'Sell')])
        self.assertEqual(opened[0].signal['against_market'], down)
        self.assertNotIn('against_market', opened[1].signal)
        skipped = [c.args[0].data for c in db.add.call_args_list if getattr(c.args[0], 'kind', '') == 'signal_skipped']
        self.assertEqual([(d['symbol'], d['reason']) for d in skipped], [('SOLUSDT', 'against_market')])

    def test_an_open_position_against_btc_uses_the_allowance(self):
        down = {'side': 'Sell', 'close': 47570., 'ema': 51731., 'period': 50, 'candle_start': 0}
        held = SimpleNamespace(symbol='XRPUSDT', side='Buy', status='open',
                               signal={'strategy': trend.STRATEGY, 'against_market': down})
        db = self.db([held])
        with patch.object(settings, 'bot_market_filter_against_max', 1):
            self.engine.open_trend_trades(db, self.bot, {'ETHUSDT': channel('Buy')}, DONCHIAN, False, down)
        self.client.open_market.assert_not_called()
        reasons = [c.args[0].data.get('reason') for c in db.add.call_args_list if getattr(c.args[0], 'kind', '') == 'signal_skipped']
        self.assertEqual(reasons, ['against_market'])

    def test_stall_allows_a_second_entry_against_btc(self):
        """8 Dec, owner's choice: while BTC makes no new low for 24h below its EMA50, 2 against are allowed."""
        down = {'side': 'Sell', 'close': 47849., 'ema': 50832., 'period': 50, 'candle_start': 0, 'stall': True, 'stall_hours': 24}
        held = SimpleNamespace(symbol='XRPUSDT', side='Buy', status='open',
                               signal={'strategy': trend.STRATEGY, 'against_market': down})
        for stall, opens in ((True, ['ETHUSDT']), (False, [])):
            db = self.db([held])
            self.client.open_market.reset_mock()
            with patch.object(settings, 'bot_market_filter_against_max', 1), \
                    patch.object(settings, 'bot_market_filter_stall_against_max', 2):
                self.engine.open_trend_trades(db, self.bot, {'ETHUSDT': channel('Buy'), 'SOLUSDT': channel('Buy')},
                                              DONCHIAN, False, {**down, 'stall': stall})
            opened = [c.args[0].symbol for c in db.add.call_args_list if getattr(c.args[0], 'symbol', None) and getattr(c.args[0], 'kind', None) is None]
            self.assertEqual(opened, opens)
            skipped = [c.args[0] for c in db.add.call_args_list if getattr(c.args[0], 'kind', '') == 'signal_skipped']
            self.assertTrue(all(e.data['reason'] == 'against_market' for e in skipped))
            self.assertIn(f"beyond the {2 if stall else 1} allowed", skipped[-1].message)

    def test_stall_reading_on_btc_candles(self):
        def bars(lows, highs, close):
            out = [SimpleNamespace(start=i, close=100., low=99., high=101.) for i in range(50)]
            out += [SimpleNamespace(start=50 + i, close=close, low=l, high=h) for i, (l, h) in enumerate(zip(lows, highs))]
            return out
        # below the EMA: the last 6 lows stay above the 6 before -> stall
        got = trend.market_direction(bars([80, 79, 78, 79, 80, 81, 82, 81, 80, 81, 82, 83], [90] * 12, 85.), 50, 6)
        self.assertEqual((got['side'], got['stall'], got['stall_hours']), ('Sell', True, 24))
        # a new low in the last 6 -> no stall
        got = trend.market_direction(bars([80, 79, 78, 79, 80, 81, 82, 81, 77, 81, 82, 83], [90] * 12, 85.), 50, 6)
        self.assertFalse(got['stall'])
        # above the EMA: no higher high in the last 6 -> stall; a new high -> none
        got = trend.market_direction(bars([110] * 12, [120, 121, 122, 121, 120, 119, 118, 119, 120, 121, 120, 119], 115.), 50, 6)
        self.assertEqual((got['side'], got['stall']), ('Buy', True))
        got = trend.market_direction(bars([110] * 12, [120, 121, 122, 121, 120, 119, 118, 119, 123, 121, 120, 119], 115.), 50, 6)
        self.assertFalse(got['stall'])
        self.assertNotIn('stall', trend.market_direction(bars([80] * 12, [90] * 12, 85.), 50))  # off by default

    def test_market_filter_off_or_unknown_keeps_both_sides(self):
        for market in (None, {}):
            db = self.db()
            self.engine.open_trend_trades(db, self.bot, {'ETHUSDT': channel('Buy'), 'BTCUSDT': channel('Sell')},
                                          DONCHIAN, False, market)
            opened = sorted(c.args[0].symbol for c in db.add.call_args_list if getattr(c.args[0], 'kind', None) is None
                            and getattr(c.args[0], 'symbol', None))
            self.assertEqual(opened, ['BTCUSDT', 'ETHUSDT'])

    def test_market_direction_from_btc_closes(self):
        bars = [SimpleNamespace(start=i, close=c) for i, c in enumerate([100.] * 49 + [90.])]
        self.assertEqual(trend.market_direction(bars, 50)['side'], 'Sell')
        bars[-1].close = 110.
        got = trend.market_direction(bars, 50)
        self.assertEqual((got['side'], got['period'], got['candle_start']), ('Buy', 50, 49))
        self.assertIsNone(trend.market_direction(bars, 0))
        self.assertIsNone(trend.market_direction(bars[:10], 50))

    def test_cycle_passes_the_market_direction_to_entries(self):
        bot = SimpleNamespace(user_id=1, status='running')
        at = datetime(2026, 11, 25, 8, 5, tzinfo=timezone.utc)
        self.engine.clock = lambda: at.timestamp()
        up = {'side': 'Buy', 'close': 1, 'ema': 0.5, 'period': 50, 'candle_start': 0}
        self.engine.scan_trend = Mock(return_value={trend.STRATEGY: {}, donchian.STRATEGY: {'B': 2}, trend.MARKET_KEY: up})
        self.engine.trend_exits = Mock()
        self.engine.open_trend_trades = Mock(return_value=None)
        with patch.object(settings, 'bot_trend_enabled', False), patch.object(settings, 'bot_donchian_enabled', True):
            self.engine.trend_cycle(self.db(), [bot])
        self.assertEqual(self.engine.open_trend_trades.call_args.args[4:], (False, up))

    def test_labels(self):
        trade = self.breakout_trade()
        trade.exchange_name, trade.network, trade.margin = 'Bybit', 'demo trading', 50.
        text = telegram.opened_text(trade)
        self.assertTrue(text.startswith('SM7X opened LONG BTCUSDT'))
        self.assertIn('Exit: managed automatically', text)
        for word in ('Breakout', 'Trend', 'Breakeven', 'Supertrend', '4h', 'channel'):
            self.assertNotIn(word, text)  # client messages never name the strategy
        for reason, shown in (('trend_flip', 'automatic exit'), ('breakeven_stop', 'protected exit'),
                              ('trailing_stop', 'protected exit'), ('rest_profit', 'profit taken')):
            trade.exit_reason, trade.exit_price, trade.pnl = reason, 104., 12.5
            closed = telegram.closed_text(trade, 30)
            self.assertIn(f'Reason: {shown}', closed)
            self.assertNotIn('Breakout', closed); self.assertNotIn('4h', closed)
        trade.exit_price = 95.9
        self.assertEqual(exit_reasons.infer(trade), 'stop_loss')
        from app.routers.bot import _trade
        trade.signal['settlement'] = {}
        trade.pnl, trade.closed_at, trade.order_id = None, None, 'o'
        row = _trade(trade)
        self.assertEqual((row['strategy'], row['take_profit']), ('donchian', None))


class CoinListTests(unittest.TestCase):
    def test_eighty_unique_crypto_coins_with_the_top_30_first(self):
        self.assertEqual(len(trend.SYMBOLS), 80)
        self.assertEqual(len(set(trend.SYMBOLS)), 80)
        self.assertEqual(trend.SYMBOLS[:30], trend.TOP30)
        self.assertTrue(all(s.endswith('USDT') for s in trend.SYMBOLS))
        for excluded in ('XAUTUSDT', 'PAXGUSDT', 'NVDAUSDT', 'TSLAUSDT', 'XAUUSDT', 'USDCUSDT'):
            self.assertNotIn(excluded, trend.SYMBOLS)
        self.assertLess(trend.PRIORITY['ENAUSDT'], trend.PRIORITY['WLFIUSDT'])
        self.assertLess(trend.PRIORITY['WIFUSDT'], trend.PRIORITY['HYPERUSDT'])
        self.assertEqual(donchian.SYMBOLS, trend.SYMBOLS)



class BingXDeferredEntryTests(unittest.TestCase):
    """A just-opened BingX position whose stop is not confirmed yet holds the next 4h entries back;
    they are retried inside the 30-minute window instead of being dropped silently."""

    def setUp(self):
        cap = patch('app.bot.engine.subscriptions.balance_cap', return_value=None); cap.start(); self.addCleanup(cap.stop)  # no plan limit
        self.client = Mock()
        self.client.taker_fee_rate.return_value = .00055
        self.client.trading_balance.return_value = (10_000., 10_000.)
        self.client.open_positions.return_value = []
        self.at = datetime(2026, 11, 25, 8, 1, tzinfo=timezone.utc)
        self.engine = Engine(client=self.client, tg=Mock(), clock=lambda: self.at.timestamp(), venue_name='BingX')
        self.engine.instrument_rules = RULES
        self.engine.keys = Mock(return_value=(SimpleNamespace(exchange_name='BingX'), 'k', 's'))
        self.engine.open_trend_one = Mock(return_value=None)
        self.bot = SimpleNamespace(id=3, user_id=10, status='running', close_positions=False, last_error=None)
        self.patches = [patch('app.exchanges.bybit._site', return_value='demo trading'),
                        patch.object(settings, 'bot_margin_mode', 'isolated'),
                        patch.object(settings, 'bot_donchian_enabled', True)]
        for p in self.patches:
            p.start()
        self.candle = int(datetime(2026, 11, 25, 4, tzinfo=timezone.utc).timestamp() * 1000)

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def db(self, tracked):
        db = Mock()
        db.scalars.return_value.all.return_value = list(tracked)
        db.get.return_value = self.bot
        return db

    unconfirmed = SimpleNamespace(symbol='UNIUSDT', status='open', signal={'strategy': trend.STRATEGY})

    def test_unconfirmed_stop_defers_instead_of_dropping(self):
        left = self.engine.open_trend_trades(self.db([self.unconfirmed]), self.bot,
                                             {'ETHUSDT': channel(), 'BTCUSDT': channel()}, DONCHIAN)
        self.assertEqual(left, ['BTCUSDT', 'ETHUSDT'])
        self.engine.open_trend_one.assert_not_called()

    def test_retry_inside_the_window_enters_once_the_stop_is_confirmed(self):
        readings = {donchian.STRATEGY: {'ETHUSDT': channel(), 'BTCUSDT': channel()}}
        self.engine.deferred_entries = (self.candle, readings, [(donchian.STRATEGY, 3, ['ETHUSDT'])])
        with patch('app.bot.engine.entry_decision'):
            self.engine.retry_deferred_entries(self.db([self.unconfirmed]))   # still unconfirmed: keep waiting
        self.engine.open_trend_one.assert_not_called()
        self.assertIsNotNone(self.engine.deferred_entries)
        self.at += timedelta(seconds=20)
        confirmed = SimpleNamespace(symbol='UNIUSDT', status='open',
                                    signal={'strategy': trend.STRATEGY, 'stop_check': {'verified_at': self.at.timestamp()}})
        self.engine.retry_deferred_entries(self.db([confirmed]))
        self.assertEqual(self.engine.open_trend_one.call_args.args[5], 'ETHUSDT')  # only the waiting coin
        self.assertIsNone(self.engine.deferred_entries)

    def test_after_the_window_it_records_the_skip_and_never_enters_late(self):
        readings = {donchian.STRATEGY: {'ETHUSDT': channel()}}
        self.engine.deferred_entries = (self.candle, readings, [(donchian.STRATEGY, 3, ['ETHUSDT'])])
        self.at = datetime(2026, 11, 25, 8, 31, tzinfo=timezone.utc)
        with patch('app.bot.engine.entry_decision') as decision:
            self.engine.retry_deferred_entries(self.db([]))
        self.engine.open_trend_one.assert_not_called()
        self.assertEqual(decision.call_args.args[3], 'protection_pending')
        self.assertIsNone(self.engine.deferred_entries)

    def test_cycle_keeps_what_is_waiting(self):
        db = self.db([])
        db.scalars.return_value.all.side_effect = [['UNIUSDT'], [self.unconfirmed]]  # open symbols, then tracked trades
        self.engine.scan_trend = Mock(return_value={trend.STRATEGY: {}, donchian.STRATEGY: {'ETHUSDT': channel()}})
        self.engine.trend_exits = Mock()
        with patch.object(settings, 'bot_trend_enabled', True):
            self.engine.trend_cycle(db, [self.bot])
        self.assertEqual(self.engine.deferred_entries[2], [(donchian.STRATEGY, 3, ['ETHUSDT'])])


if __name__ == '__main__':
    unittest.main()
