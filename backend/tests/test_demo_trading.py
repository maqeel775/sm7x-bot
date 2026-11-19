"""Bybit demo trading: real-market prices with simulated funds."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.bot.engine import Engine
from app.bot.strategy import Signal
from app.config import settings
from app.exchanges import ExchangeError, bybit


def opened(site, policy='risk_reward_v2', entry='market'):
    client = Mock()
    client.entry_executions.return_value = []
    client.taker_fee_rate.return_value = .00055
    client.open_market.return_value = client.open_limit.return_value = 'order'
    client.open_positions.return_value = []
    client.entry_quote.return_value = {}
    engine = Engine(client=client)
    engine.instrument_rules = {'T': dict(max_leverage=5, max_market_qty=1000, qty_step=.001,
                                         min_qty=.001, min_notional=5, tick=.01)}
    signal = Signal('T', 'Buy', 100, .5, 55, 95, 10000, 0, 98.8, 120)
    with patch.object(settings, 'bot_exit_policy', policy), patch.object(settings, 'bot_entry_order', entry), \
         patch('app.exchanges.bybit._site', return_value=site):
        return engine.open_one(Mock(), SimpleNamespace(user_id=1), SimpleNamespace(exchange_name='bybit'),
                               '', '', signal, 250, 2.5)


class DemoTradingTests(unittest.TestCase):
    def test_experimental_policy_and_limit_entries_run_on_demo(self):
        self.assertEqual(opened('demo trading').signal['exit_policy']['version'], 'risk_reward_v2')
        self.assertEqual(opened('demo trading', entry='limit').status, 'pending')

    def test_main_site_still_refuses_experimental_options(self):
        with self.assertRaises(ExchangeError):
            opened('main site')
        with self.assertRaises(ExchangeError):
            opened('main site', policy='legacy', entry='limit')

    def test_demo_falls_back_to_standard_taker_fee(self):
        with patch.object(bybit, '_get', side_effect=ExchangeError('not supported')), \
             patch.object(bybit, '_site', return_value='demo trading'):
            self.assertEqual(bybit.taker_fee_rate('k', 's', 'T'), settings.bybit_demo_taker_fee)
        with patch.object(bybit, '_get', side_effect=ExchangeError('down')), \
             patch.object(bybit, '_site', return_value='testnet'), self.assertRaises(ExchangeError):
            bybit.taker_fee_rate('k', 's', 'T')


if __name__ == '__main__':
    unittest.main()
