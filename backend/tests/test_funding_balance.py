import unittest
from unittest.mock import patch

from app.exchanges import bybit


class FundingBalanceTests(unittest.TestCase):
    def test_values_nonstable_funding_coin_using_public_ticker(self):
        wallet = {"balance": [{"coin": "ETH", "walletBalance": "2", "transferBalance": "1"}]}
        tickers = {"list": [{"symbol": "ETHUSDT", "lastPrice": "2000"}]}
        with patch.object(bybit, "_get", return_value=wallet), patch.object(
            bybit, "_public", return_value=tickers
        ) as market:
            balance = bybit._funding_balance("key", "secret")

        market.assert_called_once_with("/v5/market/tickers", {"category": "spot"})
        self.assertEqual(balance["total_equity"], 4000)
        self.assertEqual(balance["available"], 2000)
