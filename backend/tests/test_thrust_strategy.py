"""Momentum thrust on closed 1h candles (10 Dec 2026): its rule, its slot in the 1h pool, and Trend 4h off."""
import unittest
from pathlib import Path
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.bot import telegram, thrust, trend
from app.bot.engine import DONCHIAN_1H, HOURLY, HOURLY_TF, THRUST_1H, TREND, TREND_1H, Engine
from app.bot.strategy import Candle
from app.config import settings
from app.routers.bot import _trade
from tests.test_trend_strategy import RULES

AT = datetime(2026, 12, 8, 9, 4, tzinfo=timezone.utc)
H8 = int(datetime(2026, 12, 8, 8, tzinfo=timezone.utc).timestamp() * 1000)
DOWN = {'side': 'Sell', 'close': 47585., 'ema': 50954., 'period': 50, 'candle_start': 0}


def flat(n=260, price=100.):
    """n quiet 1h candles (range 1, so ATR about 1) ending one candle before the last one."""
    return [Candle(i * trend.HOUR_MS, price, price + .5, price - .5, price, 1.) for i in range(n)]


def with_last(o, h, l, c, base=100.):
    return flat(price=base) + [Candle(260 * trend.HOUR_MS, o, h, l, c, 1.)]


def candle_reading(side='Buy', close=110.):
    up = side == 'Buy'
    return thrust.Reading(H8, close - 3 if up else close + 3, close + .1 if up else close + 3.2,
                          close - 3.2 if up else close - .1, close, close - 10 if up else close + 10, 1.)


class ThrustRuleTests(unittest.TestCase):
    def test_strong_up_candle_above_ema200_is_a_long(self):
        r = thrust.read(with_last(100, 102.1, 99.9, 102))  # body 2 > 1.5 ATR, close in the top 5%
        self.assertEqual(r.entry_side, 'Buy')
        self.assertEqual(r.to_dict()['candle_start'], 260 * trend.HOUR_MS)

    def test_strong_down_candle_below_ema200_is_a_short(self):
        r = thrust.read(with_last(100, 100.1, 97.9, 98))
        self.assertEqual(r.entry_side, 'Sell')

    def test_small_body_or_close_away_from_the_edge_is_no_signal(self):
        self.assertIsNone(thrust.read(with_last(100, 101, 99.5, 100.8)).entry_side)  # body 0.8 ATR
        self.assertIsNone(thrust.read(with_last(100, 104, 99.9, 102)).entry_side)  # close at 51% of the range

    def test_needs_the_ema200_side(self):
        r = thrust.Reading(H8, 100, 102.1, 99.9, 102, 105, 1.)  # strong up candle but below EMA200
        self.assertIsNone(r.entry_side)
        r = thrust.Reading(H8, 100, 100.1, 97.9, 98, 95, 1.)  # strong down candle but above EMA200
        self.assertIsNone(r.entry_side)

    def test_no_signal_exit(self):
        r = thrust.read(with_last(100, 100.1, 97.9, 98))
        self.assertFalse(r.exit_due('Buy'))
        self.assertFalse(r.exit_due('Sell'))

    def test_too_few_candles(self):
        self.assertIsNone(thrust.read(flat(50)))


class ThrustEngineTests(unittest.TestCase):
    def setUp(self):
        cap = patch('app.bot.engine.subscriptions.balance_cap', return_value=None); cap.start(); self.addCleanup(cap.stop)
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
                        patch.object(settings, 'bot_thrust_enabled', True),
                        patch.object(settings, 'bot_thrust_max_positions', 1)]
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

    def test_spec_is_in_the_1h_pool_and_managed_like_the_others(self):
        self.assertEqual(HOURLY, (TREND_1H, DONCHIAN_1H, THRUST_1H))
        self.assertEqual((THRUST_1H.strategy, THRUST_1H.pool, THRUST_1H.max_positions), ('thrust_1h', '1h', 1))
        self.assertIn('thrust_1h', trend.FOUR_HOUR_STRATEGIES)  # stop, +2% close, breakeven

    def test_cycle_opens_thrust_after_trend_and_breakout(self):
        self.engine.scan_trend = Mock(return_value={TREND_1H.strategy: {'A': 1}, DONCHIAN_1H.strategy: {'B': 2},
                                                    'thrust_1h': {'C': 3}, trend.MARKET_KEY: DOWN})
        self.engine.trend_exits = Mock()
        self.engine.open_trend_trades = Mock(return_value=None)
        self.engine.trend_cycle(self.db(), [self.bot], HOURLY_TF)
        self.assertEqual([c.args[3] for c in self.engine.open_trend_trades.call_args_list], [TREND_1H, DONCHIAN_1H, THRUST_1H])
        self.assertEqual(self.engine.open_trend_trades.call_args.args[2], {'C': 3})

    def test_off_takes_no_entries(self):
        self.engine.scan_trend = Mock(return_value={TREND_1H.strategy: {}, DONCHIAN_1H.strategy: {},
                                                    'thrust_1h': {'C': 3}, trend.MARKET_KEY: DOWN})
        self.engine.trend_exits = Mock()
        self.engine.open_trend_trades = Mock(return_value=None)
        with patch.object(settings, 'bot_thrust_enabled', False):
            self.engine.trend_cycle(self.db(), [self.bot], HOURLY_TF)
        self.assertNotIn(THRUST_1H, [c.args[3] for c in self.engine.open_trend_trades.call_args_list])

    def test_opens_with_the_trend_stop_and_its_own_strategy_name(self):
        db = self.db()
        self.engine.open_trend_trades(db, self.bot, {'ETHUSDT': candle_reading('Sell', 100.)}, THRUST_1H, False, DOWN)
        trade = self.opened(db)[0]
        self.assertEqual((trade.symbol, trade.side, trade.signal['strategy']), ('ETHUSDT', 'Sell', 'thrust_1h'))
        stop = float(self.client.open_market.call_args.args[6])
        self.assertAlmostEqual(stop, 100 + settings.bot_trend_stop_atr * 1., places=2)  # stop ATR x the 1h ATR

    def test_one_slot_of_its_own(self):
        own = SimpleNamespace(symbol='XRPUSDT', side='Sell', status='open', margin=0., signal={'strategy': 'thrust_1h'})
        db = self.db([own])
        self.engine.open_trend_trades(db, self.bot, {'ETHUSDT': candle_reading('Sell', 100.)}, THRUST_1H, False, DOWN)
        self.client.open_market.assert_not_called()
        self.assertEqual(db.add.call_args.args[0].data['reason'], 'slots_full')
        other = SimpleNamespace(symbol='XRPUSDT', side='Sell', status='open', margin=0., signal={'strategy': 'donchian_1h'})
        self.engine.open_trend_trades(self.db([other]), self.bot, {'ETHUSDT': candle_reading('Sell', 100.)}, THRUST_1H, False, DOWN)
        self.client.open_market.assert_called_once()

    def test_shares_the_1h_against_btc_allowance(self):
        hourly_against = SimpleNamespace(symbol='SOLUSDT', side='Buy', status='open', margin=0.,
                                         signal={'strategy': 'donchian_1h', 'against_market': DOWN})
        with patch.object(settings, 'bot_market_filter_against_max', 1):
            db = self.db([hourly_against])
            self.engine.open_trend_trades(db, self.bot, {'ETHUSDT': candle_reading('Buy', 110.)}, THRUST_1H, False, DOWN)
        self.client.open_market.assert_not_called()
        self.assertEqual(db.add.call_args.args[0].data['reason'], 'against_market')

    def test_trend_exits_never_close_a_thrust_trade_on_a_signal(self):
        trade = SimpleNamespace(symbol='ETHUSDT', side='Sell', status='open', signal={'strategy': 'thrust_1h'})
        db = self.db([trade])
        self.engine.close_trend = Mock()
        self.engine.trend_exits(db, self.bot, {'thrust_1h': {'ETHUSDT': candle_reading('Buy', 110.)}})
        self.engine.close_trend.assert_not_called()

    def test_client_views_stay_neutral(self):
        trade = SimpleNamespace(signal={'strategy': 'thrust_1h'}, symbol='ETHUSDT', side='Buy', leverage=15,
                                margin=50., entry_price=100., stop_loss=94., take_profit=0., exchange_name='Bybit',
                                network='demo trading', qty=1.)
        text = telegram.opened_text(trade)
        self.assertIn('Exit: managed automatically', text)
        for word in ('1h', 'Momentum', 'thrust', 'Thrust'):
            self.assertNotIn(word, text)


class TrendFourHourOffTests(unittest.TestCase):
    def test_compose_turns_trend_4h_off_and_thrust_on(self):
        text = (Path(__file__).resolve().parents[2] / 'deploy' / 'compose.yml').read_text()
        self.assertIn('BOT_TREND_ENABLED: "false"', text)
        self.assertIn('BOT_THRUST_ENABLED: "true"', text)
        self.assertIn('BOT_THRUST_MAX_POSITIONS: "1"', text)

    def test_trend_4h_off_still_manages_its_open_trades(self):
        """Off means no new entries; trend_exits still closes an open Trend 4h trade on its flip."""
        engine = Engine(client=Mock(), tg=Mock(), clock=lambda: AT.timestamp())
        engine.keys = Mock(return_value=(None, 'k', 's'))
        engine.client.open_positions.return_value = [{'symbol': 'BTCUSDT', 'side': 'Buy', 'size': 1.}]
        engine.close_trend = Mock()
        trade = SimpleNamespace(symbol='BTCUSDT', side='Buy', status='open', signal={'strategy': trend.STRATEGY})
        db = Mock(); db.scalars.return_value.all.return_value = [trade]
        flip = trend.Reading(H8, 90., -1, 1, 100., 2.)
        with patch.object(settings, 'bot_trend_enabled', False):
            self.assertFalse(TREND.enabled)
            engine.trend_exits(db, SimpleNamespace(user_id=1), {trend.STRATEGY: {'BTCUSDT': flip}})
        engine.close_trend.assert_called_once()


if __name__ == '__main__':
    unittest.main()
