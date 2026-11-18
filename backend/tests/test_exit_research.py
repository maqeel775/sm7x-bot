"""Execution invariants for the offline study; no database or exchange access."""
import unittest
from unittest.mock import patch

from app.bot.exit_research import MINUTE, minute_exit, replay


class ExitResearchTests(unittest.TestCase):
    def position(self, side=1, **changes):
        return dict(side=side, stop=side*100-1, target=side*100+1.5,
                    activation=None, distance=.5, active=False, **changes)

    def test_both_barriers_uses_losing_path_for_long_and_short(self):
        for side in (1, -1):
            p = self.position(side)
            _, price = minute_exit(p, (0, 100, 102, 98, 100, 1))
            self.assertEqual(price, p['stop'])

    def test_gap_stop_fills_at_open(self):
        _, price = minute_exit(self.position(), (0, 97, 100, 96, 99, 1))
        self.assertEqual(price, 97)

    def test_same_minute_activation_and_reversal_is_not_missed(self):
        p = self.position()
        p.update(target=None, activation=101)
        updated, price = minute_exit(p, (0, 100, 102, 99.5, 101.9, 1))
        self.assertEqual(price, 101.5)
        self.assertFalse(p['active'])  # alternative paths cannot mutate one another
        self.assertTrue(updated['active'])

    def test_return_to_open_after_activation_is_not_an_opening_gap(self):
        p = self.position()
        p.update(target=None, activation=101)
        _, price = minute_exit(p, (0, 100, 102, 99.5, 100, 1))
        self.assertEqual(price, 101.5)

    def dataset(self, minutes):
        rows = {t*MINUTE: (t*MINUTE, 100, 100, 100, 100, 1) for t in range(minutes)}
        return {'T': dict(rows=rows, rates={}, cross={0: (1, 1)}, breakout={})}

    @patch('app.bot.exit_research.SYMBOLS', ('T',))
    def test_flat_price_loses_fees_and_more_slippage_worsens_it(self):
        data = self.dataset(2)
        no_slip = replay(data, 0, 2*MINUTE, 'cross_fixed_1.5R', 0)
        slip = replay(data, 0, 2*MINUTE, 'cross_fixed_1.5R', .0005)
        self.assertEqual(no_slip['trades'], 1)
        self.assertLess(no_slip['net'], 0)
        self.assertLess(slip['net'], no_slip['net'])

    @patch('app.bot.exit_research.SYMBOLS', ('T',))
    def test_time_limit_uses_open_before_later_bar_move(self):
        data = self.dataset(122)
        data['T']['rows'][120*MINUTE] = (120*MINUTE, 100, 110, 90, 100, 1)
        data['T']['rates'][60*MINUTE] = .001
        result = replay(data, 0, 122*MINUTE, 'cross_fixed_1.5R', 0)
        # Fixed sizing: 2.5 / (1 + .00055*199 + .15); funding once.
        qty = 2.5/(1+.00055*199+.15)
        self.assertAlmostEqual(result['net'], -qty*(.11+.1), places=4)


if __name__ == '__main__':
    unittest.main()
