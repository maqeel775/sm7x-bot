import unittest

from app.bot.exit_research import MINUTE
from app.bot.improve_research import confirmed
from app.bot.signal_research import HOUR, hourly_context


def minutes(hours, drift):
    out = []
    for i in range(hours*60):
        price = 100*(1+drift)**i
        out.append((i*MINUTE, price, price*1.001, price*.999, price, 1))
    return out


class ConfirmTests(unittest.TestCase):
    def test_fade_kept_only_when_price_already_moves_against_crowd(self):
        falling = hourly_context(minutes(80, -.00002))
        t = 70*HOUR + MINUTE
        self.assertEqual(confirmed({t: (-1, 1.)}, falling), {t: (-1, 1.)})  # short while falling: keep
        self.assertEqual(confirmed({t: (1, 1.)}, falling), {})               # long while falling: drop

    def test_uses_only_closed_hours(self):
        rising = hourly_context(minutes(80, .00002))
        t = 70*HOUR + MINUTE
        cut = hourly_context(minutes(71, .00002))
        self.assertEqual(confirmed({t: (1, 1.)}, rising), confirmed({t: (1, 1.)}, cut))


if __name__ == '__main__':
    unittest.main()
