import math
import unittest

from app.bot.entry_research import FILTERS, features, passes
from app.bot.exit_research import MINUTE


def rows(count):
    out = []
    for i in range(count):
        mid = 100 + 3*math.sin(i/90) + i*.0005
        out.append((i*MINUTE, mid, mid+.05, mid-.05, mid+.01*math.cos(i), 100+(i % 7)))
    return out


class EntryResearchTests(unittest.TestCase):
    def test_features_ignore_future_candles(self):
        data = rows(6*1440)
        cutoff = 5*1440*MINUTE
        prefix = features([r for r in data if r[0] < cutoff])
        full = {t: f for t, f in features(data).items() if t <= cutoff}
        self.assertTrue(prefix)
        self.assertEqual(prefix, full)

    def test_filters_are_directional(self):
        long_ok = dict(slope=1.0, stretch=.5, q_trend=1, volume=2.0, efficiency=.5)
        for name in FILTERS:
            self.assertTrue(passes(name, 1, long_ok), name)
        for name in ('trend_slope', 'confirm_15m', 'combined'):
            self.assertFalse(passes(name, -1, long_ok), name)
        self.assertFalse(passes('no_chase', 1, dict(long_ok, stretch=-1.5)))
        self.assertFalse(passes('strong_vol', 1, dict(long_ok, volume=1.2)))
        self.assertFalse(passes('not_choppy', 1, dict(long_ok, efficiency=.1)))
        self.assertFalse(passes('trend_slope', 1, None))
        self.assertTrue(passes('baseline', 1, None))


if __name__ == '__main__':
    unittest.main()
