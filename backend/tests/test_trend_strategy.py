"""Second strategy: 4h Supertrend + EMA200 with its own slots, sizing and exits."""
import random
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.bot import donchian, exit_reasons, major_trend_research as research, trend
from app.bot.engine import Engine
from app.bot.strategy import Candle
from app.config import settings
from app.exchanges import ExchangeError, bybit as bybit_module

NOW = datetime(2026, 11, 25, 8, 0, 5, tzinfo=timezone.utc)
RULES = {'BTCUSDT': dict(max_leverage=10, max_market_qty=1000, qty_step=.001, min_qty=.001, min_notional=5, tick=.01),
         'ETHUSDT': dict(max_leverage=100, max_market_qty=1000, qty_step=.001, min_qty=.001, min_notional=5, tick=.01)}


def walk(n=600, seed=7):
    rng, price, rows = random.Random(seed), 100.0, []
    for i in range(n):
        o = price
        c = max(1., o * (1 + rng.gauss(0, .02)))
        h, l = max(o, c) * (1 + abs(rng.gauss(0, .005))), min(o, c) * (1 - abs(rng.gauss(0, .005)))
        rows.append([i * trend.CANDLE_MS, o, h, l, c])
        price = c
    return rows


def reading(side='Buy', close=100., atr=2., start=0):
    direction = 1 if side == 'Buy' else -1
    return trend.Reading(start, close, direction, -direction, close - direction * 10, atr)


def trend_trade(symbol='BTCUSDT', side='Buy', status='open', **state):
    plan = trend.plan(side, 100., 2., .00055)
    return SimpleNamespace(id=7, symbol=symbol, side=side, status=status, qty=5., leverage=10, entry_price=100.,
                           stop_loss=96., take_profit=0., close_checks=0, exit_reason=None, order_link_id='x',
                           opened_at=NOW - timedelta(days=3),
                           signal={'strategy': trend.STRATEGY, 'atr': 2., 'taker_fee_rate': .00055,
                                   'trend': {**plan, 'armed': False, 'fill': 100., **state}})


class IndicatorTests(unittest.TestCase):
    def test_matches_the_backtested_indicators(self):
        rows = walk()
        highs, lows, closes = [r[2] for r in rows], [r[3] for r in rows], [r[4] for r in rows]
        self.assertEqual(trend.supertrend(highs, lows, closes), research.supertrend(rows))
        self.assertEqual(trend.ema(closes, 200), research.ema(closes, 200))
        self.assertEqual(trend.atr(highs, lows, closes), research.atr(rows))

    def test_reading_uses_only_the_last_closed_candles(self):
        rows = walk()
        candles = [Candle(r[0], r[1], r[2], r[3], r[4], 1) for r in rows]
        first = trend.read(candles[:400])
        self.assertEqual(first.start, rows[399][0])
        self.assertEqual(trend.read(candles[:400] + candles[400:]).start, rows[-1][0])
        self.assertIsNone(trend.read(candles[:trend.MIN_BARS - 1]))

    def test_entry_needs_a_flip_on_the_side_of_ema200(self):
        self.assertEqual(trend.Reading(0, 110, 1, -1, 100, 1).entry_side, 'Buy')
        self.assertIsNone(trend.Reading(0, 90, 1, -1, 100, 1).entry_side)   # flipped up below EMA200
        self.assertIsNone(trend.Reading(0, 110, 1, 1, 100, 1).entry_side)   # no flip
        self.assertEqual(trend.Reading(0, 90, -1, 1, 100, 1).entry_side, 'Sell')
        self.assertTrue(trend.Reading(0, 90, -1, -1, 100, 1).exit_due('Buy'))
        self.assertFalse(trend.Reading(0, 90, -1, -1, 100, 1).exit_due('Sell'))

    def test_breakeven_arms_at_one_r_then_closes_back_at_entry_plus_fees(self):
        state = {**trend.plan('Buy', 100., 2., .00055), 'armed': False}
        self.assertEqual((state['stop'], state['one_r']), (96., 104.))
        self.assertAlmostEqual(state['breakeven'], 100 * (1 + 2 * .00055 + trend.BREAKEVEN_BUFFER))
        state, close = trend.breakeven_step(state, 'Buy', 103.9)
        self.assertFalse(state['armed'] or close)
        state, close = trend.breakeven_step(state, 'Buy', 104.)
        self.assertTrue(state['armed'])
        self.assertFalse(close)
        self.assertFalse(trend.breakeven_step(state, 'Buy', 101.)[1])
        self.assertTrue(trend.breakeven_step(state, 'Buy', 100.1)[1])
        short = {**trend.plan('Sell', 100., 2., .00055), 'armed': True}
        self.assertTrue(trend.breakeven_step(short, 'Sell', 99.9)[1])


class TrendEngineTests(unittest.TestCase):
    def setUp(self):
        cap = patch('app.bot.engine.subscriptions.balance_cap', return_value=None); cap.start(); self.addCleanup(cap.stop)  # no plan limit
        self.client = Mock()
        self.client.taker_fee_rate.return_value = .00055
        self.client.trading_balance.return_value = (10_000., 10_000.)
        self.client.open_positions.return_value = []
        self.client.entry_executions.return_value = []
        self.client.open_market.return_value = 'order-1'
        self.engine = Engine(client=self.client, tg=Mock(), clock=lambda: NOW.timestamp())
        self.engine.tg.opened_text.return_value = 'SM7X opened LONG BTCUSDT'
        self.engine.instrument_rules = RULES
        self.engine.keys = Mock(return_value=(SimpleNamespace(exchange_name='Bybit'), 'k', 's'))
        self.bot = SimpleNamespace(user_id=1, status='running', close_positions=False, last_error=None)
        self.patches = [patch('app.exchanges.bybit._site', return_value='demo trading'),
                        patch.object(settings, 'bot_margin_mode', 'isolated')]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def db(self, tracked=()):
        db = Mock()
        db.scalars.return_value.all.return_value = list(tracked)
        return db

    def test_sizing_risks_quarter_percent_with_margin_cap_and_pair_leverage(self):
        self.engine.open_trend_trades(self.db(), self.bot, {'BTCUSDT': reading()})
        args = self.client.open_market.call_args.args
        # stop 2 ATR = 96; cost per coin 4 + fees + 0.15% = 4.2578; 0.25% of 10k = 25 USDT
        self.assertEqual(args[2:7], ('BTCUSDT', 'Buy', '5.871', '', '96.00'))
        self.client.set_leverage.assert_called_once_with('k', 's', 'BTCUSDT', 10)  # pair max 10 < 15

    def test_paid_plan_sizes_on_its_balance_limit(self):
        """8 Dec: a $5k-limit plan on a $10k account sizes as if the balance were $5k (half the size)."""
        with patch('app.bot.engine.subscriptions.balance_cap', return_value=5_000):
            self.engine.open_trend_trades(self.db(), self.bot, {'BTCUSDT': reading()})
        self.assertEqual(self.client.open_market.call_args.args[4], '2.935')  # half of 5.871, floored to step
        self.client.open_market.reset_mock()
        with patch('app.bot.engine.subscriptions.balance_cap', return_value=50_000):  # limit above the balance
            self.engine.open_trend_trades(self.db(), self.bot, {'BTCUSDT': reading()})
        self.assertEqual(self.client.open_market.call_args.args[4], '5.871')

    def test_leverage_is_fifteen_when_the_pair_allows_more(self):
        self.engine.open_trend_trades(self.db(), self.bot, {'ETHUSDT': reading()})
        self.client.set_leverage.assert_called_once_with('k', 's', 'ETHUSDT', 15)

    def test_margin_cap_binds_when_the_stop_is_tight(self):
        # 0.01 ATR: risk alone would allow ~1,400 coins; 5% margin x 15x allows ~74.
        self.engine.open_trend_trades(self.db(), self.bot, {'ETHUSDT': reading(atr=.01)})
        qty = float(self.client.open_market.call_args.args[4])
        self.assertAlmostEqual(qty, 500 / (1 / 15 + .00055) / 100, places=2)

    def test_total_margin_limit_gives_only_the_room_left(self):
        """8 Dec: open positions use 1,950 of a 20% (2,000) total limit, so the entry gets 50 margin."""
        open_ = [SimpleNamespace(symbol='T0', status='open', margin=1_950., signal={'strategy': trend.STRATEGY})]
        with patch.object(settings, 'bot_trend_total_margin_percent', 20):
            self.engine.open_trend_trades(self.db(open_), self.bot, {'ETHUSDT': reading(atr=.01)})
        qty = float(self.client.open_market.call_args.args[4])
        self.assertAlmostEqual(qty, 50 / (1 / 15 + .00055) / 100, places=2)

    def test_total_margin_limit_does_not_change_a_normal_entry(self):
        with patch.object(settings, 'bot_trend_total_margin_percent', 20):
            self.engine.open_trend_trades(self.db(), self.bot, {'BTCUSDT': reading()})
        self.assertEqual(self.client.open_market.call_args.args[4], '5.871')

    def test_total_margin_limit_full_skips_the_entry(self):
        open_ = [SimpleNamespace(symbol=f'T{i}', status='open', margin=500., signal={'strategy': trend.STRATEGY})
                 for i in range(4)]  # 2,000 = 20% of 10k
        db = self.db(open_)
        with patch.object(settings, 'bot_trend_total_margin_percent', 20), \
                patch.object(settings, 'bot_trend_max_positions', 8):
            self.engine.open_trend_trades(db, self.bot, {'ETHUSDT': reading()})
        self.client.open_market.assert_not_called()
        self.assertEqual(db.add.call_args.args[0].data['reason'], 'margin_limit')

    def test_total_margin_limit_counts_entries_of_the_same_scan(self):
        """Two tight-stop entries in one scan: the first takes 5% (500), the second only the 300 left of 800."""
        self.engine.instrument_rules = {**RULES, 'SOLUSDT': RULES['ETHUSDT']}
        with patch.object(settings, 'bot_trend_total_margin_percent', 8):
            self.engine.open_trend_trades(self.db(), self.bot, {'ETHUSDT': reading(atr=.01), 'SOLUSDT': reading(atr=.01)})
        qtys = [float(c.args[4]) for c in self.client.open_market.call_args_list]
        self.assertEqual(len(qtys), 2)
        self.assertAlmostEqual(qtys[0], 500 / (1 / 15 + .00055) / 100, places=2)
        room = 800 - qtys[0] * 100 / 15  # the first position's margin is qty x price / leverage
        self.assertAlmostEqual(qtys[1], room / (1 / 15 + .00055) / 100, places=2)
        self.assertLess(qtys[1], qtys[0] * .7)

    def test_trend_has_its_own_four_slots(self):
        main_trades = [SimpleNamespace(symbol=f'M{i}', status='open', signal={}) for i in range(4)]
        self.engine.open_trend_trades(self.db(main_trades), self.bot, {'BTCUSDT': reading()})
        self.client.open_market.assert_called_once()
        self.client.open_market.reset_mock()
        trend_trades = [SimpleNamespace(symbol=f'T{i}', status='open', signal={'strategy': trend.STRATEGY})
                        for i in range(4)]
        db = self.db(trend_trades)
        with patch.object(settings, 'bot_trend_max_positions', 4):
            self.engine.open_trend_trades(db, self.bot, {'ETHUSDT': reading()})
        self.client.open_market.assert_not_called()
        self.assertEqual(db.add.call_args.args[0].data['reason'], 'slots_full')

    def closed(self, symbol='BTCUSDT', minutes_after_start=90, strategy=trend.STRATEGY, status='closed'):
        start = datetime(2026, 11, 25, 4, 0, tzinfo=timezone.utc)
        return SimpleNamespace(symbol=symbol, status=status, margin=0., signal={'strategy': strategy},
                               closed_at=start + timedelta(minutes=minutes_after_start))

    def candle_reading(self):
        """Signal candle 04:00-08:00 UTC on 25 Nov, the candle before NOW."""
        return reading(start=int(datetime(2026, 11, 25, 4, 0, tzinfo=timezone.utc).timestamp() * 1000))

    def db2(self, tracked=(), closed=()):
        """First query: open/pending trades; second: closed trades the exit-candle check reads."""
        db = Mock()
        answers = [Mock(**{'all.return_value': list(tracked)}), Mock(**{'all.return_value': list(closed)})]
        db.scalars.side_effect = lambda *_: answers.pop(0) if answers else Mock(**{'all.return_value': []})
        return db

    def test_exit_candle_signal_is_skipped(self):
        """10 Dec: the trend trade on BTC closed at 05:30, inside the 04:00 signal candle: no re-entry."""
        db = self.db2(closed=[self.closed()])
        with patch.object(settings, 'bot_trend_skip_exit_candle', True):
            self.engine.open_trend_trades(db, self.bot, {'BTCUSDT': self.candle_reading()})
        self.client.open_market.assert_not_called()
        self.assertEqual(db.add.call_args.args[0].data['reason'], 'exited_this_candle')

    def test_exit_candle_rule_off_re_enters(self):
        with patch.object(settings, 'bot_trend_skip_exit_candle', False):
            self.engine.open_trend_trades(self.db2(closed=[self.closed()]), self.bot, {'BTCUSDT': self.candle_reading()})
        self.client.open_market.assert_called_once()

    def test_exit_before_the_signal_candle_does_not_block(self):
        """Closed at 03:59, before the 04:00 candle started: the next candle's signal is taken."""
        with patch.object(settings, 'bot_trend_skip_exit_candle', True):
            self.engine.open_trend_trades(self.db2(closed=[self.closed(minutes_after_start=-1)]), self.bot,
                                          {'BTCUSDT': self.candle_reading()})
        self.client.open_market.assert_called_once()

    def test_exit_candle_rule_is_per_strategy_and_coin(self):
        """A breakout trade on BTC or a trend trade on ETH that closed in the candle does not block BTC trend."""
        others = [self.closed(strategy=donchian.STRATEGY), self.closed(symbol='ETHUSDT'),
                  self.closed(status='cancelled')]
        with patch.object(settings, 'bot_trend_skip_exit_candle', True):
            self.engine.open_trend_trades(self.db2(closed=others), self.bot, {'BTCUSDT': self.candle_reading()})
        self.assertEqual(self.client.open_market.call_args.args[2], 'BTCUSDT')

    def test_exit_candle_skip_takes_no_slot(self):
        """BTC is skipped for its exit candle; ETH still gets the free slot in the same scan."""
        start = int(datetime(2026, 11, 25, 4, 0, tzinfo=timezone.utc).timestamp() * 1000)
        trend_open = [SimpleNamespace(symbol=f'T{i}', status='open', margin=0., signal={'strategy': trend.STRATEGY})
                      for i in range(3)]
        with patch.object(settings, 'bot_trend_skip_exit_candle', True), \
                patch.object(settings, 'bot_trend_max_positions', 4):
            self.engine.open_trend_trades(self.db2(trend_open, [self.closed()]), self.bot,
                                          {'BTCUSDT': reading(start=start), 'ETHUSDT': reading(start=start)})
        self.assertEqual([c.args[2] for c in self.client.open_market.call_args_list], ['ETHUSDT'])

    def test_never_opens_a_coin_already_held(self):
        held = [SimpleNamespace(symbol='BTCUSDT', status='open', signal={})]
        self.engine.open_trend_trades(self.db(held), self.bot, {'BTCUSDT': reading()})
        self.client.open_market.assert_not_called()

    def test_main_strategy_slots_ignore_trend_trades(self):
        tracked = [SimpleNamespace(symbol=f'T{i}', status='open', signal={'strategy': trend.STRATEGY}) for i in range(2)]
        self.engine.open_one = Mock(return_value=None)
        signal = SimpleNamespace(symbol='XUSDT', side='Buy', to_dict=lambda: {'symbol': 'XUSDT', 'side': 'Buy'})
        with patch.object(settings, 'bot_max_positions', 2):
            self.engine.open_trades(self.db(tracked), self.bot, [signal])
        self.engine.open_one.assert_called_once()

    def test_no_time_limit_and_breakeven_closes_after_one_r(self):
        trade = trend_trade()
        position = dict(symbol='BTCUSDT', side='Buy', size=5., entry_price=100., mark_price=104.5)
        with patch.object(settings, 'bot_max_hold_minutes', 120):
            self.client.open_positions.return_value = [position]
            self.engine.manage(self.db([trade]), self.bot)
            self.assertTrue(trade.signal['trend']['armed'])
            self.client.close_market.assert_not_called()
            self.client.open_positions.return_value = [dict(position, mark_price=100.1)]
            self.engine.manage(self.db([trade]), self.bot)
        self.client.close_market.assert_called_once()
        self.assertEqual((trade.status, trade.exit_reason), ('closing', 'breakeven_stop'))

    def test_supertrend_flip_closes_at_the_four_hour_close(self):
        trade = trend_trade()
        self.client.open_positions.return_value = [dict(symbol='BTCUSDT', side='Buy', size=5., mark_price=98.)]
        flip = trend.Reading(0, 97., -1, 1, 90., 2.)
        self.engine.trend_exits(self.db([trade]), self.bot, {trend.STRATEGY: {'BTCUSDT': flip}})
        self.assertEqual((trade.status, trade.exit_reason), ('closing', 'trend_flip'))

    def test_scan_reads_each_listed_coin_once_per_closed_four_hour_candle(self):
        candle = self.engine.closed_trend_candle()
        self.assertEqual(candle, int(datetime(2026, 11, 25, 4, tzinfo=timezone.utc).timestamp() * 1000))
        rows = walk(400)
        shift = candle - rows[-1][0]
        self.client.candles.return_value = [[r[0] + shift, *r[1:], 1.] for r in rows]
        db = Mock()
        with patch.object(self.engine, 'refresh_market'), patch('app.bot.engine.time.sleep'):
            readings = self.engine.scan_trend(db, candle)
        self.assertEqual(set(readings[trend.STRATEGY]), {'BTCUSDT', 'ETHUSDT'})  # the other 28 are not in RULES
        self.assertEqual(set(readings[donchian.STRATEGY]), {'BTCUSDT', 'ETHUSDT'})  # same candles, one read
        self.assertEqual(self.client.candles.call_args.args[1:3], ('240', 500))
        self.assertIsNone(readings[trend.MARKET_KEY])  # market filter off by default
        with patch.object(self.engine, 'refresh_market'), patch('app.bot.engine.time.sleep'), \
                patch.object(settings, 'bot_market_filter_ema', 50):
            filtered = self.engine.scan_trend(db, candle)
        closes = [r[4] for r in rows]
        self.assertEqual(filtered[trend.MARKET_KEY]['side'], 'Buy' if closes[-1] > trend.ema(closes, 50)[-1] else 'Sell')
        self.assertEqual(filtered[trend.MARKET_KEY]['candle_start'], candle)
        self.assertIn('only.', db.add.call_args.args[0].message)  # internal scan note; clients see only counts
        with patch.object(self.engine, 'refresh_market'), patch('app.bot.engine.time.sleep'):
            stale = self.engine.scan_trend(db, candle + trend.CANDLE_MS)
        self.assertEqual(stale, {trend.STRATEGY: {}, donchian.STRATEGY: {}, trend.MARKET_KEY: None})  # stale candle

    def test_cycle_enters_only_near_the_close_but_always_checks_exits(self):
        bot = SimpleNamespace(user_id=1, status='running')
        db = self.db()
        db.scalars.return_value.all.return_value = []
        for minutes, entries in ((5, 1), (45, 0)):
            with self.subTest(minutes=minutes):
                at = datetime(2026, 11, 25, 8, tzinfo=timezone.utc) + timedelta(minutes=minutes)
                self.engine.clock = lambda: at.timestamp()
                self.engine.last_trend_candle = None
                self.engine.scan_trend = Mock(return_value={})
                self.engine.trend_exits = Mock()
                self.engine.open_trend_trades = Mock()
                with patch.object(settings, 'bot_trend_enabled', True), patch.object(settings, 'bot_donchian_enabled', False):
                    self.engine.trend_cycle(db, [bot])
                self.engine.trend_exits.assert_called_once()
                self.assertEqual(self.engine.open_trend_trades.call_count, entries)

    def test_exchange_stop_is_the_only_inferred_close(self):
        trade = SimpleNamespace(exchange_name='BingX', side='Buy', entry_price=100., stop_loss=96., take_profit=0.,
                                exit_price=95.9, signal={'strategy': trend.STRATEGY})
        self.assertEqual(exit_reasons.infer(trade), 'stop_loss')
        trade.exit_price = 112.
        self.assertEqual(exit_reasons.infer(trade), 'closed_on_exchange')


class StopOnlyOrderTests(unittest.TestCase):
    def test_bybit_entry_without_take_profit_sends_only_the_stop(self):
        from app.exchanges import bybit
        with patch.object(bybit, '_post', return_value={'orderId': '1'}) as post:
            bybit.open_market('k', 's', 'BTCUSDT', 'Buy', '1', '', '90', 'link')
        body = post.call_args.args[3]
        self.assertNotIn('takeProfit', body)
        self.assertEqual(body['stopLoss'], '90')
        with patch.object(bybit, '_post', return_value={'orderId': '1'}) as post:
            bybit.open_market('k', 's', 'BTCUSDT', 'Buy', '1', '110', '90', 'link')
        self.assertEqual(post.call_args.args[3]['takeProfit'], '110')

    def test_bingx_and_weex_entries_without_take_profit(self):
        from app.exchanges.bingx import BingX
        from app.exchanges.weex import Weex
        bingx = BingX()
        with patch.object(bingx, 'hedge', return_value=True), \
                patch.object(bingx, 'call', return_value={'order': {'orderId': 5}}) as call:
            bingx.open_market('k', 's', 'BTCUSDT', 'Buy', '1', '', '90', 'link')
        params = call.call_args.args[1]
        self.assertNotIn('takeProfit', params)
        self.assertIn('stopLoss', params)
        weex = Weex()
        with patch.object(weex, 'call', return_value={'orderId': 5}) as call:
            weex.open_market('k', 's', 'BTCUSDT', 'Buy', '1', '', '90', 'link')
        params = call.call_args.args[1]
        self.assertNotIn('tpTriggerPrice', params)
        self.assertEqual(params['slTriggerPrice'], '90')


if __name__ == '__main__':
    unittest.main()


class HalfProfitTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.close_market.return_value = 'half-1'
        self.engine = Engine(client=self.client, tg=Mock(), clock=lambda: NOW.timestamp())
        self.engine.instrument_rules = RULES
        self.bot = SimpleNamespace(user_id=1, status='running', close_positions=False)
        self.patch = patch.object(settings, 'bot_trend_half_profit_percent', 2.0)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()

    def manage(self, trade, mark, size=5., book=None):
        book = mark if book is None else book
        self.client.entry_quote.return_value = dict(bid=book, ask=book)
        position = dict(symbol='BTCUSDT', side=trade.side, size=size, entry_price=100., mark_price=mark)
        self.engine.manage_trend(Mock(), self.bot, 'k', 's', trade, position)

    def test_due_only_once_at_two_percent(self):
        state = {'fill': 100., 'half_done': False}
        self.assertFalse(trend.half_profit_due(state, 'Buy', 101.9, 2))
        self.assertTrue(trend.half_profit_due(state, 'Buy', 102., 2))
        self.assertTrue(trend.half_profit_due(state, 'Sell', 98., 2))
        self.assertFalse(trend.half_profit_due({**state, 'half_done': True}, 'Buy', 110., 2))
        self.assertFalse(trend.half_profit_due(state, 'Buy', 110., 0))

    def test_books_half_then_keeps_breakeven_at_one_r_for_the_rest(self):
        trade = trend_trade()
        self.manage(trade, 102.1)
        self.assertEqual(self.client.close_market.call_args.args[2:5], ('BTCUSDT', 'Buy', '2.500'))
        self.assertEqual(trade.status, 'open')
        self.assertTrue(trade.signal['trend']['half_done'])
        self.assertFalse(trade.signal['trend']['armed'])  # +2% < +1R (4%): breakeven still waits
        self.client.close_market.reset_mock()
        self.manage(trade, 101., size=2.5)               # back near entry: the rest is not closed
        self.client.close_market.assert_not_called()
        self.manage(trade, 104.2, size=2.5)              # +1R arms breakeven
        self.assertTrue(trade.signal['trend']['armed'])
        self.manage(trade, 100.1, size=2.5)              # back to breakeven: close the remaining half
        self.assertEqual(self.client.close_market.call_args.args[4], '2.500')
        self.assertEqual((trade.status, trade.exit_reason), ('closing', 'breakeven_stop'))

    def test_half_booked_moves_the_rest_to_breakeven(self):
        """BOT_TREND_BREAKEVEN_ON_HALF: after the half is booked, the rest cannot end in a loss."""
        with patch.object(settings, 'bot_trend_half_profit_percent', 1.6), \
                patch.object(settings, 'bot_trend_breakeven_on_half', True):
            trade = trend_trade(side='Sell')
            self.manage(trade, 98.3)                      # short: +1.7% in favour, mark and book agree
            self.assertEqual(self.client.close_market.call_args.args[2:5], ('BTCUSDT', 'Sell', '2.500'))
            state = trade.signal['trend']
            self.assertTrue(state['half_done'] and state['armed'])
            self.assertEqual(state['armed_by'], 'half')
            self.client.close_market.reset_mock()
            self.manage(trade, 99.0, size=2.5)            # still in profit: the rest keeps running
            self.client.close_market.assert_not_called()
            self.manage(trade, state['breakeven'] + .01, size=2.5)  # back to entry plus fees
            self.assertEqual(self.client.close_market.call_args.args[4], '2.500')
            self.assertEqual((trade.status, trade.exit_reason), ('closing', 'breakeven_stop'))

    def test_half_lock_keeps_the_rest_in_profit(self):
        """BOT_TREND_HALF_LOCK_PERCENT: the rest closes at +0.5% from the fill, not at entry plus fees."""
        with patch.object(settings, 'bot_trend_half_profit_percent', 1.6), \
                patch.object(settings, 'bot_trend_breakeven_on_half', True), \
                patch.object(settings, 'bot_trend_half_lock_percent', 0.5):
            trade = trend_trade()
            self.manage(trade, 101.7)                     # long +1.7%: half booked
            state = trade.signal['trend']
            self.assertAlmostEqual(state['breakeven'], 100.5)
            self.assertEqual(state['lock_percent'], 0.5)
            self.client.close_market.reset_mock()
            self.manage(trade, 100.6, size=2.5)           # still above +0.5%: keeps running
            self.client.close_market.assert_not_called()
            self.manage(trade, 100.49, size=2.5)          # back to +0.5%: the rest closes in profit
            self.assertEqual((trade.status, trade.exit_reason), ('closing', 'breakeven_stop'))

    def test_book_below_the_level_closes_before_the_mark_gets_there(self):
        """BTWUSDT 1 Dec: the mark sat at the level while the bid was 0.5-0.8% lower."""
        with patch.object(settings, 'bot_trend_breakeven_on_half', True), \
                patch.object(settings, 'bot_trend_half_lock_percent', 0.5):
            trade = trend_trade(half_done=True, half_qty=2.5, armed=True, armed_by='half')
            self.manage(trade, 101.0, size=2.5, book=101.0)   # moves the old rest to +0.5%
            self.assertAlmostEqual(trade.signal['trend']['breakeven'], 100.5)
            self.client.close_market.assert_not_called()
            self.manage(trade, 100.8, size=2.5, book=100.45)  # mark above, bid already below
            self.assertEqual((trade.status, trade.exit_reason), ('closing', 'breakeven_stop'))

    def test_short_lock_sits_below_entry(self):
        state = trend.plan('Sell', 100., 2., .00055)
        self.assertAlmostEqual(trend.locked_breakeven({**state, 'fill': 100.}, 'Sell', 100., 0.5), 99.5)
        self.assertAlmostEqual(trend.locked_breakeven({**state, 'fill': 100.}, 'Sell', 100., 0.), state['breakeven'])

    def test_without_the_setting_breakeven_still_waits_for_one_r(self):
        with patch.object(settings, 'bot_trend_half_profit_percent', 1.6), \
                patch.object(settings, 'bot_trend_breakeven_on_half', False):
            trade = trend_trade(side='Sell')
            self.manage(trade, 98.3)
            self.assertTrue(trade.signal['trend']['half_done'])
            self.assertFalse(trade.signal['trend']['armed'])

    def test_half_below_the_exchange_minimum_is_skipped_once(self):
        trade = trend_trade()
        trade.qty = .001
        self.manage(trade, 102.5, size=.001)
        self.client.close_market.assert_not_called()
        self.assertEqual(trade.signal['trend']['half_skipped'], 'below_order_minimum')
        self.manage(trade, 103., size=.001)
        self.client.close_market.assert_not_called()


class StopDistanceTests(unittest.TestCase):
    def test_stop_and_one_r_follow_the_atr_setting(self):
        with patch.object(settings, 'bot_trend_stop_atr', 3.0):
            long, short = trend.plan('Buy', 100., 2., .00055), trend.plan('Sell', 100., 2., .00055)
        self.assertEqual((long['stop'], long['one_r'], long['unit_r']), (94., 106., 6.))
        self.assertEqual((short['stop'], short['one_r']), (106., 94.))
        with patch.object(settings, 'bot_trend_stop_atr', 2.0):
            self.assertEqual(trend.plan('Buy', 100., 2., .00055)['stop'], 96.)


class BybitDepthQuoteTests(unittest.TestCase):
    def test_depth_adds_levels_and_asks_for_200(self):
        book = {'s': 'BTCUSDT', 'ts': 1, 'b': [['100', '2'], ['99', '5']], 'a': [['101', '1']]}
        with patch.object(bybit_module, '_public', return_value=book) as public:
            quote = bybit_module.entry_quote('BTCUSDT', with_depth=True)
        self.assertEqual(public.call_args.args[1]['limit'], 200)
        self.assertEqual((quote['bid'], quote['depth']['bids'][1]), (100., ['99', '5']))
        with patch.object(bybit_module, '_public', return_value=book) as public:
            self.assertNotIn('depth', bybit_module.entry_quote('BTCUSDT'))
        self.assertEqual(public.call_args.args[1]['limit'], 1)


class ProfitTargetTests(unittest.TestCase):
    """BOT_TREND_TAKE_PROFIT_PERCENT (1 Dec, owner's choice): close the whole position at +2% from
    the fill instead of booking half at +1.6%, confirmed on the order book like the other profit exits."""

    def setUp(self):
        self.client = Mock()
        self.client.close_market.return_value = 'close-1'
        self.engine = Engine(client=self.client, tg=Mock(), clock=lambda: NOW.timestamp(), venue_name='BingX')
        self.engine.instrument_rules = RULES
        self.bot = SimpleNamespace(user_id=1, status='running', close_positions=False)
        self.patches = [patch.object(settings, 'bot_trend_take_profit_percent', 2.0),
                        patch.object(settings, 'bot_trend_half_profit_percent', 0.)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def manage(self, trade, mark, bid, ask=None, size=5., bids=None, asks=None):
        ask = bid if ask is None else ask
        self.client.entry_quote.return_value = dict(
            bid=bid, ask=ask, depth=dict(bids=bids or [[bid, 1000.]], asks=asks or [[ask, 1000.]], mark=None))
        position = dict(symbol='BTCUSDT', side=trade.side, size=size, entry_price=100., mark_price=mark)
        with patch('app.bot.engine.record', autospec=True) as record:
            self.engine.manage_trend(Mock(), self.bot, 'k', 's', trade, position)
        return record

    def test_long_closes_everything_at_two_percent(self):
        trade = trend_trade()
        self.manage(trade, 101.9, 101.9)
        self.client.close_market.assert_not_called()
        self.manage(trade, 102., 102.)
        self.assertEqual(self.client.close_market.call_args.args[2:5], ('BTCUSDT', 'Buy', '5.000'))
        self.assertEqual((trade.status, trade.exit_reason), ('closing', 'profit_target'))
        self.assertFalse(trade.signal['trend'].get('half_done'))

    def test_short_uses_the_ask(self):
        trade = trend_trade(side='Sell')
        self.manage(trade, 97.9, 97.9, ask=98.05)   # mark past -2%, ask not yet
        self.client.close_market.assert_not_called()
        self.manage(trade, 97.9, 97.9, ask=98.0)
        self.assertEqual((trade.status, trade.exit_reason), ('closing', 'profit_target'))

    def test_waits_for_the_book_and_says_so_once(self):
        trade = trend_trade()
        record = self.manage(trade, 102.5, 101.8)
        self.client.close_market.assert_not_called()
        self.assertEqual(record.call_args.args[2], 'trend_exit_waiting')
        self.assertTrue(trade.signal['trend']['target_waiting_for_book'])
        self.manage(trade, 102.5, 102.1)
        self.assertEqual(trade.exit_reason, 'profit_target')

    def test_a_rest_left_from_a_half_also_closes_at_the_target(self):
        trade = trend_trade(half_done=True, half_qty=2.5, armed=True, armed_by='half', lock_percent=0.5,
                            breakeven=100.5)
        self.manage(trade, 102.2, 102.2, size=2.5)
        self.assertEqual(self.client.close_market.call_args.args[4], '2.500')
        self.assertEqual(trade.exit_reason, 'profit_target')

    def test_thin_book_waits_until_the_whole_quantity_clears_the_target(self):
        """The best bid alone is past +2%, but closing 5 would walk the book to 101.74 on average."""
        trade = trend_trade()
        record = self.manage(trade, 102.3, 102.1, bids=[[102.1, 2.], [101.5, 10.]])
        self.client.close_market.assert_not_called()
        self.assertEqual(record.call_args.args[2], 'trend_exit_waiting')
        self.assertIn('101.74', record.call_args.args[3])
        self.manage(trade, 102.3, 102.1, bids=[[102.1, 2.], [102.0, 3.], [101., 50.]])  # averages 102.04
        self.assertEqual(trade.exit_reason, 'profit_target')
        self.assertAlmostEqual(trade.signal['trend']['target_vwap'], 102.04)
        self.assertEqual(self.client.entry_quote.call_args.kwargs, {'with_depth': True})

    def test_book_too_thin_for_the_quantity_waits(self):
        trade = trend_trade(side='Sell')
        record = self.manage(trade, 97.5, 97.9, asks=[[97.9, 1.], [97.95, 1.]])
        self.client.close_market.assert_not_called()
        self.assertIn('too thin', record.call_args.args[3])

    def test_book_vwap(self):
        self.assertAlmostEqual(trend.book_vwap([['10', '1'], ['9', '3']], 2), 9.5)
        self.assertIsNone(trend.book_vwap([['10', '1']], 2))
        self.assertIsNone(trend.book_vwap([['x', '1']], 1))
        self.assertIsNone(trend.book_vwap([['10', '1']], 0))

    def test_off_when_zero(self):
        with patch.object(settings, 'bot_trend_take_profit_percent', 0.):
            trade = trend_trade()
            self.manage(trade, 110., 110.)
            self.client.close_market.assert_not_called()
            self.assertFalse(trend.profit_target_due({'fill': 100.}, 'Buy', 100., 110., 0))


class BookPriceGateTests(unittest.TestCase):
    """A demo book can sit away from the mark price: WEEX demo CCUSDT traded at 0.0723 while its
    mark fell to 0.0701, so a +1% half close on the mark filled at a loss. Profit exits now wait
    until the order-book close price is in profit too."""

    def setUp(self):
        self.client = Mock()
        self.client.close_market.return_value = 'half-1'
        self.engine = Engine(client=self.client, tg=Mock(), clock=lambda: NOW.timestamp(), venue_name='WEEX')
        self.engine.instrument_rules = RULES
        self.bot = SimpleNamespace(user_id=1, status='running', close_positions=False)
        self.patches = [patch.object(settings, 'bot_trend_half_profit_percent', 1.0),
                        patch.object(settings, 'bot_trend_rest_close_minutes', 60)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def manage(self, trade, mark, quote, size=5.):
        if isinstance(quote, Exception):
            self.client.entry_quote.side_effect = quote
        else:
            self.client.entry_quote.side_effect = None
            self.client.entry_quote.return_value = quote
        position = dict(symbol='BTCUSDT', side=trade.side, size=size, entry_price=100., mark_price=mark)
        db = Mock()
        with patch('app.bot.engine.record', autospec=True) as record:  # catches calls the real record() rejects
            self.engine.manage_trend(db, self.bot, 'k', 's', trade, position)
        return record

    def test_short_half_waits_for_the_ask_then_books_at_it(self):
        trade = trend_trade(side='Sell')
        record = self.manage(trade, 97., dict(bid=100.05, ask=100.1))  # mark +3%, book still above entry
        self.client.close_market.assert_not_called()
        self.assertFalse(trade.signal['trend'].get('half_done'))
        self.assertEqual(record.call_args.args[2], 'trend_exit_waiting')
        record = self.manage(trade, 97., dict(bid=100.05, ask=100.1))  # said once
        record.assert_not_called()
        self.manage(trade, 97., dict(bid=98.9, ask=98.95))              # book reaches +1%: booked
        self.assertEqual(self.client.close_market.call_count, 1)
        state = trade.signal['trend']
        self.assertTrue(state['half_done'])
        self.assertEqual((state['half_mark'], state['half_book']), (97., 98.95))

    def test_long_half_uses_the_bid(self):
        trade = trend_trade()
        self.manage(trade, 102., dict(bid=100.9, ask=101.2))  # bid below +1%
        self.client.close_market.assert_not_called()
        self.manage(trade, 102., dict(bid=101., ask=101.2))
        self.client.close_market.assert_called_once()

    def test_unreadable_book_holds_the_exit(self):
        trade = trend_trade(side='Sell')
        self.manage(trade, 97., ExchangeError('WEEX order book is unavailable or stale.'))
        self.client.close_market.assert_not_called()
        self.assertTrue(trade.signal['trend']['half_waiting_for_book'])

    def test_rest_waits_until_the_book_is_net_positive(self):
        trade = trend_trade(side='Sell', half_done=True, half_qty=2.5,
                            half_at=(NOW - timedelta(minutes=120)).isoformat())
        self.manage(trade, 99.5, dict(bid=100.0, ask=100.06), size=2.5)  # mark in profit, ask above entry
        self.client.close_market.assert_not_called()
        self.assertEqual(trade.status, 'open')
        self.manage(trade, 99.5, dict(bid=99.4, ask=99.5), size=2.5)
        self.assertEqual((trade.status, trade.exit_reason), ('closing', 'rest_profit'))

    def test_breakeven_stop_does_not_wait_for_the_book(self):
        trade = trend_trade(armed=True)
        self.manage(trade, 100.1, dict(bid=90., ask=90.1))
        self.assertEqual((trade.status, trade.exit_reason), ('closing', 'breakeven_stop'))


class HalfBookingTests(unittest.TestCase):
    """The realized half is read from the exchange fills of the half-close order."""

    def setUp(self):
        self.client = Mock()
        self.engine = Engine(client=self.client, tg=Mock(), clock=lambda: NOW.timestamp())

    def half_trade(self, side='Sell'):
        trade = trend_trade()
        trade.side, trade.entry_price, trade.qty = side, 100., 10.
        trade.signal = {**trade.signal, 'taker_fee_rate': .0005,
                        'entry_fees': {'totals': {'USDT': .5}, 'complete': True},
                        'trend': {**trade.signal['trend'], 'half_done': True, 'half_qty': 5., 'half_order_id': 'h1'}}
        return trade

    def test_books_net_half_from_fills(self):
        trade = self.half_trade()
        self.client.order_executions.return_value = [
            dict(qty=3., price=99., fee=.15, fee_currency='USDT', time='1795600000000'),
            dict(qty=2., price=98.5, fee=.1, fee_currency='USDT', time='1795600001000')]
        self.engine.book_trend_half('k', 's', trade)
        state = trade.signal['trend']
        # short: (100 - 98.8) * 5 = 6.0, minus exit fees .25 and half the entry fee .25
        self.assertAlmostEqual(state['half_pnl'], 5.5)
        self.assertAlmostEqual(state['half_exit_price'], 98.8)
        self.assertTrue(state['half_booked_at'].startswith('2026-11-25'))
        self.client.order_executions.reset_mock()
        self.engine.book_trend_half('k', 's', trade)  # booked once
        self.client.order_executions.assert_not_called()

    def test_waits_for_the_full_half_fill(self):
        trade = self.half_trade()
        self.client.order_executions.return_value = [dict(qty=2., price=99., fee=.1, fee_currency='USDT', time=1)]
        self.engine.book_trend_half('k', 's', trade)
        self.assertNotIn('half_pnl', trade.signal['trend'])
        self.client.order_executions.side_effect = ExchangeError('down')
        self.engine.book_trend_half('k', 's', trade)
        self.assertNotIn('half_pnl', trade.signal['trend'])


class BybitHalfFillTests(unittest.TestCase):
    def test_uses_filled_order_totals_when_executions_are_missing(self):
        from app.exchanges import bybit
        order = {'orderId': 'o1', 'symbol': 'TAOUSDT', 'orderStatus': 'Filled', 'cumExecQty': '17.702',
                 'avgPrice': '174.63', 'cumExecFee': '1.87023666', 'updatedTime': '1795605880968'}
        with patch.object(bybit, '_pages', return_value=[]), patch.object(bybit, '_get', return_value={'list': [order]}):
            fills = bybit.order_executions('k', 's', 'TAOUSDT', 'o1')
        self.assertEqual([(f['qty'], f['price'], f['fee']) for f in fills], [(17.702, 174.63, 1.87023666)])
        with patch.object(bybit, '_pages', return_value=[]), \
                patch.object(bybit, '_get', return_value={'list': [{**order, 'orderStatus': 'PartiallyFilled'}]}):
            self.assertEqual(bybit.order_executions('k', 's', 'TAOUSDT', 'o1'), [])


class RestCloseTests(unittest.TestCase):
    """BOT_TREND_REST_CLOSE_MINUTES after a half close: book the rest once it is net positive."""

    def setUp(self):
        self.client = Mock()
        self.engine = Engine(client=self.client, tg=Mock(), clock=lambda: NOW.timestamp())
        self.engine.instrument_rules = RULES
        self.bot = SimpleNamespace(user_id=1, status='running', close_positions=False)
        self.patches = [patch.object(settings, 'bot_trend_half_profit_percent', 1.0),
                        patch.object(settings, 'bot_trend_rest_close_minutes', 60)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def trade(self, minutes_ago):
        trade = trend_trade(half_done=True, half_qty=2.5, half_at=(NOW - timedelta(minutes=minutes_ago)).isoformat())
        trade.signal['taker_fee_rate'] = .0005
        return trade

    def manage(self, trade, mark, book=None):
        book = mark if book is None else book
        self.client.entry_quote.return_value = dict(bid=book, ask=book)
        position = dict(symbol='BTCUSDT', side='Buy', size=2.5, entry_price=100., mark_price=mark)
        self.engine.manage_trend(Mock(), self.bot, 'k', 's', trade, position)

    def test_waits_an_hour_then_books_rest_in_net_profit(self):
        trade = self.trade(59)
        self.manage(trade, 100.5)
        self.client.close_market.assert_not_called()
        trade = self.trade(61)
        self.manage(trade, 100.5)
        self.assertEqual((trade.status, trade.exit_reason), ('closing', 'rest_profit'))
        self.assertEqual(self.client.close_market.call_args.args[4], '2.500')

    def test_rest_that_does_not_cover_fees_keeps_the_plan(self):
        trade = self.trade(120)
        self.manage(trade, 100.15)  # +0.15% does not cover 0.05% + 0.05% fees and the 0.05% buffer
        self.manage(trade, 98.)     # in loss: stop and trend exit stay in charge
        self.client.close_market.assert_not_called()
        self.assertEqual(trade.status, 'open')
        self.manage(trade, 100.2)   # back in net profit later: booked
        self.assertEqual(trade.exit_reason, 'rest_profit')

    def test_off_without_setting_or_half(self):
        with patch.object(settings, 'bot_trend_rest_close_minutes', 0):
            self.manage(self.trade(120), 101.)
        trade = trend_trade()
        self.manage(trade, 100.5)
        self.client.close_market.assert_not_called()


class BybitHalfQtyTests(unittest.TestCase):
    def test_bybit_keeps_entry_qty_after_half_close(self):
        engine = Engine(client=Mock(), tg=Mock(), clock=lambda: NOW.timestamp())
        trade = trend_trade(half_done=True, half_qty=2.5)
        engine.sync_trend_fill(trade, dict(size=2.5, entry_price=100.))
        self.assertEqual(trade.qty, 5.)  # settlement matches the 5.0 entry order against both closes
        trade = trend_trade()
        engine.sync_trend_fill(trade, dict(size=4.9, entry_price=100.))
        self.assertEqual(trade.qty, 4.9)
