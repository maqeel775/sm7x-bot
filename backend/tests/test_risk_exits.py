import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.bot import risk_exits
from app.bot.engine import Engine
from app.bot.strategy import Signal
from app.config import settings
from app.exchanges import ExchangeError


class RiskExitTests(unittest.TestCase):
    def open(self, side='Buy', anchor=None, limit=None, site='testnet'):
        client = Mock()
        client.entry_executions.return_value = []
        client.taker_fee_rate.return_value = .00055
        client.open_market.return_value = 'order'
        client.open_positions.return_value = []
        engine = Engine(client=client)
        engine.instrument_rules = {'T': dict(max_leverage=5, max_market_qty=1000,
                                  qty_step=.001, min_qty=.001, min_notional=5, tick=.01)}
        signal = Signal('T', side, 100, .5, 55, 95, 10000, 0,
                        anchor if anchor is not None else (99 if side=='Buy' else 101),
                        limit if limit is not None else (110 if side=='Buy' else 90))
        with patch.object(settings, 'bot_exit_policy', 'risk_reward_v1'), patch('app.exchanges.bybit._site', return_value=site):
            trade = engine.open_one(Mock(), SimpleNamespace(user_id=1),
                       SimpleNamespace(exchange_name='bybit'), '', '', signal, 250, 2.5)
        return trade, client, engine

    def test_target_covers_net_reward_for_both_sides(self):
        for side, stop in [('Buy', 99), ('Sell', 101)]:
            policy = risk_exits.policy_snapshot(.5, stop, .15, .02)
            p = risk_exits.plan(side, 100, .00055, .01, policy)
            sign = 1 if side == 'Buy' else -1
            net = sign*(p['target']-100)-.00055*(p['target']+100)-.17
            self.assertGreaterEqual(net+1e-9, 1.5*p['unit_risk'])
            net_at_activation = sign*(p['activation']-100)-.00055*(p['activation']+100)-.17
            self.assertGreaterEqual(net_at_activation+1e-9, p['unit_risk'])
            self.assertGreater(sign*(p['target']-p['activation']), 0)

    def test_adaptive_reward_fits_rounded_target_for_both_sides(self):
        for side, stop in [('Buy', 99), ('Sell', 101)]:
            policy = risk_exits.policy_snapshot(.5, stop, .15, .02, 'risk_reward_v2')
            for reward in (1., .9, .8):
                limit = risk_exits.plan(side, 100, .00055, .01, {**policy, 'reward_risk': reward})['target']
                fitted = risk_exits.fit_spot_reward(side, 100, .00055, .01, policy, limit)
                self.assertEqual(fitted['reward_risk'], reward)
                self.assertEqual(fitted['initial_stop'], stop)
            fitted = risk_exits.fit_spot_reward(side, 100, .00055, .01, policy, 100)
            target = risk_exits.plan(side, 100, .00055, .01, fitted)['target']
            self.assertFalse(risk_exits.has_target_room(side, target, 100))
            self.assertEqual(policy['reward_risk'], 1.)

    def test_early_trail_protects_bmt_before_observed_peak_and_mirrors_for_shorts(self):
        entry, tick, fee = .022141, .000001, .00055
        for side, sign in [('Buy', 1), ('Sell', -1)]:
            policy = risk_exits.policy_snapshot(.000326692, entry-sign*.000327, .15, .02,
                                               'risk_reward_v2', .8)
            original = risk_exits.plan(side, entry, fee, tick, policy)
            early = risk_exits.plan(side, entry, fee, tick,
                                   {**policy, 'trail_gap_cap_percent': .05, 'trail_lock_percent': .05})
            self.assertTrue(early['trail_enabled'])
            self.assertEqual(early['target'], original['target'])
            self.assertLess(sign*(early['activation']-entry), .022322-entry)
            self.assertGreater(sign*(original['activation']-entry), .022322-entry)
            trigger = early['activation']-sign*early['distance']
            net = sign*(trigger-entry)-fee*(entry+trigger)-entry*.0017
            self.assertGreaterEqual(net, entry*.0005-1e-12)

    def test_demo_floor_tracks_volatility_and_respects_structure(self):
        for atr, expected in ((.1, .9), (.7, 1.05), (1.5, 1.2)):
            floor = risk_exits.volatility_floor_percent(100, atr, 1.2)
            self.assertAlmostEqual(floor, expected)
        for side, swing in (('Buy', 98), ('Sell', 102)):
            self.assertEqual(risk_exits.structural_stop(side, 100, .1, swing, .01, .9), swing)

    def test_keeps_exchange_tp_and_risk_budget(self):
        for side in ('Buy', 'Sell'):
            trade, client, engine = self.open(side)
            self.assertLessEqual(trade.signal['risk']['estimated_loss_usdt'], 2.5)
            self.assertEqual(trade.signal['exit_policy']['version'], 'risk_reward_v1')
            self.assertNotIn('floating_tp', trade.signal)
            client.set_take_profit.assert_not_called()
            client.set_trailing_stop.assert_called_once()
            # Restart/config changes must not reset a successfully registered trail.
            engine.add_trailing_stop(Mock(), SimpleNamespace(user_id=1), '', '', trade, {'tick': .01})
            client.set_trailing_stop.assert_called_once()

    def test_insufficient_space_skips_before_order_or_leverage_change(self):
        trade, client, _ = self.open(limit=100.2)
        self.assertIsNone(trade)
        client.open_market.assert_not_called()
        client.set_leverage.assert_not_called()

    def test_wider_structure_reduces_size(self):
        tight, _, _ = self.open(anchor=99)
        wide, _, _ = self.open(anchor=98)
        self.assertLess(wide.qty, tight.qty)

    def test_experimental_policy_rejects_mainnet(self):
        with self.assertRaises(ExchangeError):
            self.open(site='main site')

    def test_fill_adjustment_keeps_original_stop_and_net_target(self):
        trade, client, engine = self.open()
        stop = trade.stop_loss
        engine.sync_fill_target(Mock(), SimpleNamespace(user_id=1), '', '', trade,
                                dict(entry_price=100.1, size=trade.qty, take_profit=0), {'tick': .01})
        expected = risk_exits.plan('Buy', 100.1, .00055, .01, trade.signal['exit_policy'])
        self.assertEqual(trade.take_profit, expected['target'])
        self.assertEqual(trade.stop_loss, stop)
        self.assertNotEqual(client.set_take_profit.call_args.args[-1], '0')

    def test_trailing_api_failure_keeps_fixed_tp(self):
        trade, client, engine = self.open()
        trade.signal.pop('trailing')
        client.set_trailing_stop.side_effect = ExchangeError('temporary failure')
        result = engine.add_trailing_stop(Mock(), SimpleNamespace(user_id=1), '', '', trade, {'tick': .01})
        self.assertIsNone(result)
        client.set_take_profit.assert_not_called()

    def test_existing_legacy_position_keeps_legacy_exits_after_enable(self):
        client = Mock()
        client.entry_executions.return_value = []
        engine = Engine(client=client)
        trade = SimpleNamespace(id=1, symbol='T', side='Buy', entry_price=100,
                                signal={'taker_fee_rate': .00055, 'floating_tp': True})
        with patch.object(settings, 'bot_exit_policy', 'risk_reward_v1'):
            result = engine.add_trailing_stop(Mock(), SimpleNamespace(user_id=1), '', '', trade, {'tick': .01})
        self.assertEqual(result['distance'], .05)
        self.assertNotIn('exit_policy', trade.signal)


if __name__ == '__main__':
    unittest.main()
