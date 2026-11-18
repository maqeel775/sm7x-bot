import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from datetime import datetime, timezone

from app.bot import basis
from app.exchanges import ExchangeError


class BasisTests(unittest.TestCase):
    def setUp(self):
        self.db, self.engine = Mock(), Mock()
        self.now = datetime.now(timezone.utc)
        self.engine.now.return_value = self.now
        self.bot = SimpleNamespace(user_id=1, close_positions=False)
        self.trade = SimpleNamespace(symbol='SOLUSDT', signal=dict(
            phase='short_entry', planned='1', gross='1.002', short_qty='0', spot_qty='0',
            short_floor='101', spot_cap='100', cash='0', orders=[], spot_min='1',spot_step='.001',
            fs='.001',fp='.00055'),opened_at=self.now,order_link_id='basis-test',user_id=1,
            status='pending',margin=100,entry_price=101)
    def run_sequence(self, rows):
        with patch.object(basis.api,'_post') as post, patch.object(basis,'lookup',side_effect=rows), patch.object(basis.api,'_pages',return_value=[]):
            basis.advance(self.engine,self.db,self.bot,self.trade,'','')
        return [c.args[-1] for c in post.call_args_list]
    def fill(self,qty,value,currency='USDT',fee='.05'):
        return dict(orderStatus='Filled',cumExecQty=qty,cumExecValue=value,cumFeeDetail={currency:fee})
    def test_hedge_uses_net_spot_after_base_fee(self):
        orders=self.run_sequence([self.fill('1','101'),self.fill('1.002','100.2','SOL','.001002')])
        self.assertEqual(self.trade.status,'open')
        self.assertEqual(self.trade.signal['spot_qty'],'1.000998')
        self.assertEqual([o['timeInForce'] for o in orders],['FOK','FOK'])
    def test_failed_spot_unwinds_short(self):
        orders=self.run_sequence([self.fill('1','101'),dict(orderStatus='Cancelled',cumExecQty='0'),self.fill('1','101.2')])
        self.assertTrue(orders[-1]['reduceOnly'])
        self.assertEqual(self.trade.status,'closed')
        self.assertAlmostEqual(self.trade.pnl,-.30)
    def test_ambiguous_order_does_not_duplicate(self):
        self.trade.signal['intent']=basis.order_spec(self.trade)
        with self.assertRaises(ExchangeError), patch.object(basis.api,'_post') as post, patch.object(basis,'lookup',return_value=None):
            basis.advance(self.engine,self.db,self.bot,self.trade,'','')
        post.assert_not_called()
    def test_zero_first_fill_skips_spot(self):
        orders=self.run_sequence([dict(orderStatus='Cancelled',cumExecQty='0')])
        self.assertEqual(len(orders),1)
        self.db.delete.assert_called_once_with(self.trade)
