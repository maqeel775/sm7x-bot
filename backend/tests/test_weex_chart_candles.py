import unittest
from unittest.mock import patch

from app.exchanges.weex import Weex

END = 1795882320000  # a closed trade's exit time


class WeexHistoryCandleTests(unittest.TestCase):
    """WEEX historyKlines rejects endTime unless startTime is sent with it (code -1128),
    which left the Overview chart blank for a WEEX account's last closed trade."""

    def bars(self, interval):
        with patch.object(Weex, 'call', return_value=[]) as call:
            Weex().bars('TRUMPUSDT', interval, 180, END)
        return call.call_args.args

    def test_closed_trade_chart_sends_start_and_end(self):
        path, params = self.bars('15')
        self.assertEqual(path, 'market/historyKlines')
        self.assertEqual(params['endTime'], END)
        self.assertEqual(params['limit'], 100)
        self.assertEqual(params['startTime'], END - 99 * 15 * 60000)

    def test_hour_interval_window(self):
        _, params = self.bars('60')
        self.assertEqual(params['interval'], '1h')
        self.assertEqual(params['startTime'], END - 99 * 60 * 60000)

    def test_live_chart_keeps_recent_klines(self):
        with patch.object(Weex, 'call', return_value=[]) as call:
            Weex().bars('TRUMPUSDT', '15', 180, None)
        path, params = call.call_args.args
        self.assertEqual(path, 'market/klines')
        self.assertNotIn('startTime', params)


if __name__ == '__main__':
    unittest.main()
