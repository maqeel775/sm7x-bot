import unittest
from unittest.mock import patch

from app.bot.exit_research import MINUTE, replay
from app.bot.timeframe_research import breakout_signals


class TimeframeResearchTests(unittest.TestCase):
    def test_larger_candle_signals_use_only_fully_closed_data(self):
        rows = [(i*MINUTE, 100+i*.001, 100+i*.001+.0015,
                 100+i*.001-.001, 100+i*.001+.001, 100) for i in range(8*1440)]
        cutoff = 6*1440*MINUTE
        for minutes in (15, 30, 60, 240):
            with self.subTest(minutes=minutes):
                prefix = breakout_signals([r for r in rows if r[0] < cutoff], minutes)
                full = {t: s for t, s in breakout_signals(rows, minutes).items() if t <= cutoff}
                self.assertTrue(prefix)
                self.assertEqual(prefix, full)
                self.assertTrue(all(t % (minutes*MINUTE) == 0 for t in prefix))

    @patch('app.bot.exit_research.SYMBOLS', ('T',))
    def test_longer_hold_is_explicit_and_does_not_change_default(self):
        rows = {i*MINUTE: (i*MINUTE, 100, 100, 100, 100, 1) for i in range(362)}
        rows[200*MINUTE] = (200*MINUTE, 100, 102, 100, 102, 1)
        data = {'T': dict(rows=rows, rates={}, breakout={0: (1, 1)}, cross={})}
        default = replay(data, 0, 362*MINUTE, 'breakout_fixed_1.5R', 0)
        longer = replay(data, 0, 362*MINUTE, 'breakout_fixed_1.5R', 0, max_hold_minutes=360)
        self.assertEqual(default['avg_hold_minutes'], 120)
        self.assertEqual(default['time_exits'], 1)
        self.assertEqual(longer['avg_hold_minutes'], 200)
        self.assertEqual(longer['time_exits'], 0)
        self.assertLess(default['net'], 0)
        self.assertGreater(longer['net'], 0)

    def test_invalid_hold_limit_is_rejected(self):
        with self.assertRaises(ValueError):
            replay({}, 0, MINUTE, 'breakout_fixed_1.5R', 0, max_hold_minutes=0)


if __name__ == '__main__':
    unittest.main()
