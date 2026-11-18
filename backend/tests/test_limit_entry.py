import unittest
from unittest.mock import patch

from app.bot.exit_research import MINUTE, replay


def flat(n, price=100.):
    return {i*MINUTE: (i*MINUTE, price, price, price, price, 1) for i in range(n)}


@patch('app.bot.exit_research.SYMBOLS', ('T',))
class LimitEntryTests(unittest.TestCase):
    def data(self, rows):
        return {'T': dict(rows=rows, rates={}, cross={MINUTE: (1, 1.)}, breakout={})}

    def test_touch_without_trading_through_does_not_fill(self):
        result = replay(self.data(flat(30)), 0, 30*MINUTE, 'cross_fixed_1.5R', 0, limit_wait_minutes=3)
        self.assertEqual(result['trades'], 0)
        self.assertEqual(result['unfilled_limits'], 1)

    def test_fill_at_limit_pays_maker_fee_and_no_entry_slippage(self):
        rows = flat(60)
        rows[2*MINUTE] = (2*MINUTE, 100, 100, 99.9, 100, 1)   # trades through 100
        rows[3*MINUTE] = (3*MINUTE, 100, 101.6, 100, 101.6, 1)  # 1.5R target 101.5
        maker = replay(self.data(rows), 0, 60*MINUTE, 'cross_fixed_1.5R', .001,
                       limit_wait_minutes=3, entry_fee=.0002)
        self.assertEqual(maker['trades'], 1)
        exit_price = 101.5*(1-.001)
        qty = maker['net']/((exit_price-100)-.00055*exit_price-.0002*100)
        self.assertGreater(qty, 0)
        market = replay(self.data(rows), 0, 60*MINUTE, 'cross_fixed_1.5R', .001)
        self.assertGreater(maker['expectancy'], market['expectancy'])

    def test_market_entry_default_is_unchanged(self):
        result = replay(self.data(flat(30)), 0, 30*MINUTE, 'cross_fixed_1.5R', 0)
        self.assertNotIn('unfilled_limits', result)

    def test_negative_wait_is_rejected(self):
        with self.assertRaises(ValueError):
            replay({}, 0, MINUTE, 'cross_fixed_1.5R', 0, limit_wait_minutes=-1)


if __name__ == '__main__':
    unittest.main()
