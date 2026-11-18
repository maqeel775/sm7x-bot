import unittest

from app.bot.exit_research import MINUTE
from app.bot.signal_research import HOUR, at, funding_signals, hourly_context, strength_signals


def minutes(hours, drift):
    out = []
    for i in range(hours*60):
        price = 100*(1+drift)**i
        out.append((i*MINUTE, price, price*1.001, price*.999, price, 1))
    return out


class SignalResearchTests(unittest.TestCase):
    def test_hourly_values_wait_for_closed_bar(self):
        context = hourly_context(minutes(80, .00001))
        t = 60*HOUR
        self.assertIsNotNone(at(context, t))
        self.assertEqual(at(context, t), at(context, t+HOUR-MINUTE))
        self.assertNotEqual(at(context, t), at(context, t+HOUR))

    def test_funding_fades_extremes_using_only_past_rates(self):
        context = hourly_context(minutes(80, 0))
        rates = {i*8*HOUR: .0001 for i in range(8)}
        rates.update({i*8*HOUR: .00005 + i*1e-7 for i in range(8, 30)})
        rates[30*8*HOUR] = .0005
        rates[31*8*HOUR] = -.0003
        signals = funding_signals(rates, context)
        early = {t for t in rates if t < 21*8*HOUR}
        self.assertFalse(early & {t-MINUTE for t in signals})
        self.assertEqual(signals[30*8*HOUR+MINUTE][0], -1)
        self.assertEqual(signals[31*8*HOUR+MINUTE][0], 1)
        cut = funding_signals({t: r for t, r in rates.items() if t <= 30*8*HOUR}, context)
        self.assertEqual(cut, {t: s for t, s in signals.items() if t <= 30*8*HOUR+MINUTE})

    def test_strength_longs_leader_and_shorts_laggard(self):
        contexts = {'UP': hourly_context(minutes(80, .00002)),
                    'FLAT': hourly_context(minutes(80, 0)),
                    'DOWN': hourly_context(minutes(80, -.00002))}
        signals = strength_signals(contexts, 0, 80*HOUR)
        self.assertTrue(signals['UP'])
        self.assertTrue(all(side == 1 for side, _ in signals['UP'].values()))
        self.assertTrue(all(side == -1 for side, _ in signals['DOWN'].values()))
        self.assertFalse(signals['FLAT'])


if __name__ == '__main__':
    unittest.main()
