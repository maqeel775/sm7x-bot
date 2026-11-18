import unittest

from app.bot.exit_research import MINUTE
from app.bot.sr_research import pivot_stop, pivots


def bars_from(lows, minutes=15):
    rows = []
    for j, low in enumerate(lows):
        for m in range(minutes):
            t = (j*minutes+m)*MINUTE
            rows.append((t, low+1, low+2, low, low+1, 1))
    return rows


class PivotTests(unittest.TestCase):
    def test_pivot_waits_for_two_closed_bars_after_it(self):
        lows = [106]*20 + [105, 104, 103, 100, 103, 104, 105, 106] + [107]*20
        table = pivots(bars_from(lows), 15)
        confirmed_at = (25+1)*15*MINUTE  # close of bar 25, two bars after the pivot
        self.assertIsNone(pivot_stop(1, 102, confirmed_at-MINUTE, table, 15))
        stop = pivot_stop(1, 102, confirmed_at, table, 15)
        self.assertIsNotNone(stop)
        self.assertLess(stop, 100)

    def test_pivot_above_entry_or_too_far_is_ignored(self):
        lows = [106]*20 + [105, 104, 103, 100, 103, 104, 105, 106] + [107]*20
        table = pivots(bars_from(lows), 15)
        t = 40*15*MINUTE
        self.assertIsNone(pivot_stop(1, 99, t, table, 15))    # pivot not below entry
        self.assertIsNone(pivot_stop(1, 110, t, table, 15))   # about 9% away, over the 3% cap


if __name__ == '__main__':
    unittest.main()
