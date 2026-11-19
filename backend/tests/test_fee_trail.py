"""risk_reward_v2: closer TP, trailing from fee break-even, and holding winners past the time limit."""
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.bot import risk_exits
from app.bot.engine import Engine
from app.bot.strategy import Signal
from app.config import settings

FEE, TICK = .00055, .01


def net(side, entry, price, policy):
    """Net profit per unit at an exit price, after both taker fees and the buffer."""
    sign = 1 if side == 'Buy' else -1
    buffer = (policy['execution_percent'] + policy['buffer_percent']) / 100 * entry
    return sign * (price - entry) - FEE * (entry + price) - buffer


class FeeTrailPlanTests(unittest.TestCase):
    def plans(self, side, stop):
        v1 = risk_exits.plan(side, 100, FEE, TICK, risk_exits.policy_snapshot(.5, stop, .15, .02))
        policy = risk_exits.policy_snapshot(.5, stop, .15, .02, 'risk_reward_v2')
        return v1, risk_exits.plan(side, 100, FEE, TICK, policy), policy

    def test_v2_target_is_closer_but_still_one_r_after_fees(self):
        for side, stop in (('Buy', 99), ('Sell', 101)):
            with self.subTest(side=side):
                v1, v2, policy = self.plans(side, stop)
                sign = 1 if side == 'Buy' else -1
                self.assertLess(sign * (v2['target'] - 100), sign * (v1['target'] - 100))
                self.assertGreaterEqual(net(side, 100, v2['target'], policy) + 1e-9, v2['unit_risk'])

    def test_v2_trail_starts_once_fees_are_covered(self):
        for side, stop in (('Buy', 99), ('Sell', 101)):
            with self.subTest(side=side):
                v1, v2, policy = self.plans(side, stop)
                sign = 1 if side == 'Buy' else -1
                # Activates much earlier than v1's +1R ...
                self.assertLess(sign * (v2['activation'] - 100), sign * (v1['activation'] - 100))
                # ... but only after the fee break-even price, so the first trailing stop
                # (activation minus distance) does not give back the fees.
                self.assertGreaterEqual(sign * (v2['activation'] - v2['break_even']) + 1e-9, v2['distance'])
                first_stop = v2['activation'] - sign * v2['distance']
                self.assertGreaterEqual(net(side, 100, first_stop, policy), -TICK)
                self.assertTrue(v2['trail_enabled'])

    def test_v1_snapshots_are_unchanged(self):
        policy = risk_exits.policy_snapshot(.5, 99, .15, .02)
        self.assertEqual(policy['version'], 'risk_reward_v1')
        self.assertEqual(policy['reward_risk'], 1.5)
        self.assertNotIn('trail_risk', policy)

    def test_engine_saves_v2_policy_on_new_trades(self):
        client = Mock()
        client.entry_executions.return_value = []
        client.taker_fee_rate.return_value = FEE
        client.open_market.return_value = 'order'
        client.open_positions.return_value = []
        engine = Engine(client=client)
        engine.instrument_rules = {'T': dict(max_leverage=5, max_market_qty=1000, qty_step=.001,
                                             min_qty=.001, min_notional=5, tick=TICK)}
        signal = Signal('T', 'Buy', 100, .5, 55, 95, 10000, 0, 99, 110)
        with patch.object(settings, 'bot_exit_policy', 'risk_reward_v2'), \
             patch('app.exchanges.bybit._site', return_value='testnet'):
            trade = engine.open_one(Mock(), SimpleNamespace(user_id=1), SimpleNamespace(exchange_name='bybit'),
                                    '', '', signal, 250, 2.5)
        self.assertEqual(trade.signal['exit_policy']['version'], 'risk_reward_v2')
        expected = risk_exits.plan('Buy', 100, FEE, TICK, trade.signal['exit_policy'])
        self.assertEqual(trade.take_profit, expected['target'])
        client.set_trailing_stop.assert_called_once()


class HoldWhileInProfitTests(unittest.TestCase):
    def manage(self, mark, side='Buy', fee=FEE, hold_in_profit=True, signal=None):
        now = datetime(2026, 11, 19, tzinfo=timezone.utc)
        trade = SimpleNamespace(id=1, symbol='TESTUSDT', side=side, status='open',
                                opened_at=now - timedelta(minutes=150), close_checks=0, stop_loss=99,
                                signal=signal if signal is not None else {'taker_fee_rate': fee},
                                order_link_id='t')
        client = Mock()
        client.entry_executions.return_value = []
        client.open_positions.return_value = [dict(symbol='TESTUSDT', side=side, size=2,
                                                   entry_price=100, mark_price=mark, unrealised_pnl=0)]
        engine = Engine(client=client, clock=lambda: now.timestamp())
        engine.keys = Mock(return_value=(None, 'key', 'secret'))
        engine.sync_fill_target = Mock()
        engine.add_trailing_stop = Mock(return_value=None)
        engine.finish = Mock()
        engine.instrument_rules = {'TESTUSDT': {'qty_step': .01}}
        db = Mock()
        db.scalars.return_value.all.return_value = [trade]
        with patch.object(settings, 'bot_max_hold_minutes', 120), \
             patch.object(settings, 'bot_hold_while_in_profit', hold_in_profit):
            engine.manage(db, SimpleNamespace(user_id=3, status='running'))
        return engine, client, trade

    def test_profit_after_fees_stays_open_and_keeps_trailing(self):
        for side, mark in (('Buy', 100.5), ('Sell', 99.5)):
            with self.subTest(side=side):
                engine, client, trade = self.manage(mark, side)
                client.close_market.assert_not_called()
                engine.add_trailing_stop.assert_called_once()
                self.assertEqual(trade.status, 'open')
                self.assertIn('hold_extended', trade.signal)

    def test_gross_profit_that_does_not_cover_fees_still_closes(self):
        # +0.05 per unit gross is less than ~0.11 of fees on both legs.
        _, client, trade = self.manage(100.05)
        client.close_market.assert_called_once()
        self.assertEqual(trade.exit_reason, 'time_limit')

    def test_losing_or_unknown_fee_or_disabled_closes(self):
        for kwargs in (dict(mark=99.5), dict(mark=101, signal={}), dict(mark=101, hold_in_profit=False)):
            with self.subTest(**{k: str(v) for k, v in kwargs.items()}):
                _, client, trade = self.manage(**kwargs)
                client.close_market.assert_called_once()
                self.assertEqual(trade.exit_reason, 'time_limit')


if __name__ == '__main__':
    unittest.main()


class TakeProfitStepTests(unittest.TestCase):
    def setUp(self):
        self.policy = risk_exits.policy_snapshot(.5, 98.8, .15, .02, 'risk_reward_v2')
        self.client = Mock()
        self.engine = Engine(client=self.client)
        self.base = risk_exits.plan('Buy', 100, FEE, TICK, self.policy)

    def trade(self, side='Buy', policy=None):
        return SimpleNamespace(id=1, symbol='T', side=side, entry_price=100, take_profit=self.base['target'],
                               signal={'taker_fee_rate': FEE, 'exit_policy': policy or self.policy})

    def step(self, trade, mark):
        position = dict(entry_price=100, mark_price=mark, size=2)
        self.engine.step_take_profit(Mock(), SimpleNamespace(user_id=1), '', '', trade, position, {'tick': TICK})

    def test_tp_waits_for_live_trail_and_net_profit(self):
        trade = self.trade()
        self.step(trade, self.base['activation'] - .05)  # in gross profit, trail not live yet
        self.client.set_take_profit.assert_not_called()
        self.assertEqual(trade.take_profit, self.base['target'])

    def test_tp_moves_ahead_of_price_at_most_three_times_then_stays_fixed(self):
        trade, targets = self.trade(), [self.base['target']]
        for _ in range(6):
            self.step(trade, trade.take_profit - .01)  # price almost at the current TP
            targets.append(trade.take_profit)
        self.assertEqual(trade.signal['tp_steps'], 3)
        self.assertEqual(self.client.set_take_profit.call_count, 3)
        self.assertEqual(len(set(targets)), 4)
        self.assertEqual(targets, sorted(targets))
        expected = risk_exits.plan('Buy', 100, FEE, TICK, self.policy, 3)['target']
        self.assertEqual(trade.take_profit, expected)

    def test_no_step_while_price_is_far_from_tp(self):
        trade = self.trade()
        step_size = risk_exits.plan('Buy', 100, FEE, TICK, self.policy, 1)['target'] - self.base['target']
        self.step(trade, self.base['target'] - step_size - .05)
        self.client.set_take_profit.assert_not_called()

    def test_short_moves_tp_down(self):
        policy = risk_exits.policy_snapshot(.5, 101.2, .15, .02, 'risk_reward_v2')
        base = risk_exits.plan('Sell', 100, FEE, TICK, policy)
        trade = SimpleNamespace(id=1, symbol='T', side='Sell', entry_price=100, take_profit=base['target'],
                                signal={'taker_fee_rate': FEE, 'exit_policy': policy})
        self.step(trade, base['target'] + .01)
        self.assertLess(trade.take_profit, base['target'])
        self.assertEqual(trade.signal['tp_steps'], 1)

    def test_v1_trades_and_failed_updates_keep_their_tp(self):
        v1 = self.trade(policy=risk_exits.policy_snapshot(.5, 98.8, .15, .02))
        self.step(v1, 110)
        self.client.set_take_profit.assert_not_called()
        from app.exchanges import ExchangeError
        self.client.set_take_profit.side_effect = ExchangeError('busy')
        trade = self.trade()
        self.step(trade, trade.take_profit - .01)
        self.assertEqual(trade.take_profit, self.base['target'])
        self.assertNotIn('tp_steps', trade.signal)

    def test_fill_sync_keeps_the_stepped_tp(self):
        trade = self.trade()
        self.step(trade, trade.take_profit - .01)
        stepped = trade.take_profit
        trade.qty, trade.leverage, trade.stop_loss = 2, 5, 98.8
        self.client.set_take_profit.reset_mock()
        self.engine.sync_fill_target(Mock(), SimpleNamespace(user_id=1), '', '', trade,
                                     dict(entry_price=100, size=2, take_profit=stepped), {'tick': TICK})
        self.assertEqual(trade.take_profit, stepped)
        self.client.set_take_profit.assert_not_called()


class MaxStopDistanceTests(unittest.TestCase):
    def open(self, anchor, limit_percent=2.5, side='Buy'):
        client = Mock()
        client.entry_executions.return_value = []
        client.taker_fee_rate.return_value = FEE
        client.open_market.return_value = 'order'
        client.open_positions.return_value = []
        engine = Engine(client=client)
        engine.instrument_rules = {'T': dict(max_leverage=5, max_market_qty=1000, qty_step=.001,
                                             min_qty=.001, min_notional=5, tick=TICK)}
        target = 120 if side == 'Buy' else 80
        signal = Signal('T', side, 100, .5, 55, 95, 10000, 0, anchor, target)
        db = Mock()
        with patch.object(settings, 'bot_exit_policy', 'risk_reward_v2'), \
             patch.object(settings, 'bot_max_stop_percent', limit_percent), \
             patch('app.exchanges.bybit._site', return_value='testnet'):
            trade = engine.open_one(db, SimpleNamespace(user_id=1), SimpleNamespace(exchange_name='bybit'),
                                    '', '', signal, 250, 2.5)
        return trade, client

    def test_wick_stop_beyond_limit_skips_before_any_order(self):
        for side, anchor in (('Buy', 93), ('Sell', 107)):  # ~7% stops, like the SUI testnet wick
            with self.subTest(side=side):
                trade, client = self.open(anchor, side=side)
                self.assertIsNone(trade)
                client.set_leverage.assert_not_called()
                client.open_market.assert_not_called()

    def test_normal_stop_still_trades(self):
        trade, client = self.open(98.8)  # 1.2% stop
        self.assertIsNotNone(trade)
        client.open_market.assert_called_once()

    def test_zero_disables_the_limit(self):
        trade, _ = self.open(93, limit_percent=0)
        self.assertIsNotNone(trade)
