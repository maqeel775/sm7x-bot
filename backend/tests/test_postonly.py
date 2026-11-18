import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace
from app.exchanges import bybit, ExchangeError
from app.bot.engine import Engine

class PostOnlyTests(unittest.TestCase):
    def test_order_cannot_take_liquidity(self):
        with patch.object(bybit, '_post', return_value={'orderId': 'o'}) as post:
            bybit.open_limit('', '', 'BTCUSDT', 'Buy', '1', '100', '110', '90', 'link')
        self.assertEqual(post.call_args.args[3]['timeInForce'], 'PostOnly')
        self.assertEqual(post.call_args.args[3]['stopLoss'], '90')

    def test_execution_filter_and_deduplication(self):
        row = dict(execId='e', orderLinkId='l', symbol='BTCUSDT', execType='Trade',
                   execFee='0.02', execQty='1', execPrice='100', isMaker=True)
        with patch.object(bybit, '_pages', return_value=[row, row, {**row, 'execId':'other', 'orderLinkId':'other'}]):
            fills = bybit.entry_executions('', '', 'BTCUSDT', 'l')
        self.assertEqual(len(fills), 1)
        self.assertEqual(fills[0]['fee'], .02)

    def test_partial_fee_snapshot_retries_and_never_double_counts(self):
        client = Mock()
        engine = Engine(client=client)
        trade = SimpleNamespace(id=1, symbol='T', order_link_id='l', qty=2, signal={})
        fill = dict(id='a', qty=1, fee=.02, fee_currency='USDT', is_maker=True)
        client.entry_executions.side_effect = [[], [fill], [fill, {**fill, 'id':'b', 'fee':-.01}]]
        for _ in range(3): engine.capture_entry_fees(Mock(), '', '', trade)
        self.assertTrue(trade.signal['entry_fees']['complete'])
        self.assertAlmostEqual(trade.signal['entry_fees']['totals']['USDT'], .01)
        engine.capture_entry_fees(Mock(), '', '', trade)
        self.assertEqual(client.entry_executions.call_count, 3)

    def test_fee_failure_does_not_abort_management(self):
        client = Mock()
        client.entry_executions.side_effect = ExchangeError('delayed')
        trade = SimpleNamespace(id=1, symbol='T', order_link_id='l', qty=1, signal={})
        Engine(client=client).capture_entry_fees(Mock(), '', '', trade)
        self.assertEqual(trade.signal, {})
