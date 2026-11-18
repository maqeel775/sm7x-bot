import unittest
from unittest.mock import patch
from app.exchanges import bybit, ExchangeError
from app.bot.strategy import spot_reference_side

class PerpOnlyTests(unittest.TestCase):
    def test_spot_orders_are_blocked_before_network(self):
        with patch.object(bybit, '_request') as request, self.assertRaises(ExchangeError):
            bybit._post('/v5/order/create','','',{'category':'spot','side':'Buy'})
        request.assert_not_called()

    def test_uses_executable_sides_of_both_books(self):
        self.assertEqual(spot_reference_side((100,100.1),(101,101.1)), 'Sell')
        self.assertEqual(spot_reference_side((100,100.1),(99,99.1)), 'Buy')
        self.assertIsNone(spot_reference_side((99,101),(100,101)))
