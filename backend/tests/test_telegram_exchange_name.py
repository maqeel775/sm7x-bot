import unittest
from types import SimpleNamespace

from app.bot import telegram


def trade(exchange="BingX", **extra):
    values = dict(exchange_name=exchange, side="Buy", symbol="BTCUSDT", entry_price=65000.0, exit_price=65500.0,
                  qty=0.01, leverage=15, margin=43.33, take_profit=65600.0, stop_loss=64700.0, pnl=4.2,
                  network="demo trading", exit_reason="take_profit", signal={})
    values.update(extra)
    return SimpleNamespace(**values)


class TelegramExchangeNameTests(unittest.TestCase):
    def test_every_exchange_is_named_on_open_and_close(self):
        for name in ("Bybit", "BingX", "WEEX"):
            opened = telegram.opened_text(trade(name)).splitlines()[0]
            closed = telegram.closed_text(trade(name), 12).splitlines()[0]
            self.assertEqual(opened, f"SM7X opened LONG BTCUSDT on {name}")
            self.assertEqual(closed, f"SM7X closed LONG BTCUSDT on {name}")

    def test_closed_on_exchange_reason_names_that_exchange(self):
        text = telegram.closed_text(trade("WEEX", exit_reason="closed_on_bybit"), 5)
        self.assertIn("Reason: closed on WEEX", text)
        self.assertNotIn("Bybit", text)

    def test_summary_names_the_exchange(self):
        self.assertEqual(telegram.summary_text("2026-11-24", 39, 20, 19, -12.5, "Bybit").splitlines()[0],
                         "SM7X daily summary for 2026-11-24 (Bybit)")
        self.assertEqual(telegram.summary_text("2026-11-24", 3, 3, 0, 1.0).splitlines()[0],
                         "SM7X daily summary for 2026-11-24")

    def test_summary_counts_the_closed_trades_behind_the_pnl(self):
        self.assertEqual(telegram.summary_text("2026-12-04", 8, 8, 0, 307.74, "Bybit", 5),
                         "SM7X daily summary for 2026-12-04 (Bybit)\nClosed trades: 8 (8 won, 0 lost)\n"
                         "PnL: +307.74 USDT\nNew entries: 5")
        self.assertIn("Below the target of 4 entries", telegram.summary_text("2026-12-04", 1, 0, 1, -5, None, 2, 4))

    def test_account_name_follows_the_brand(self):
        self.assertEqual(telegram.with_account("SM7X closed SHORT BTCUSDT on Bybit\nPnL: +1 USDT", "Ai"),
                         "SM7X · Ai closed SHORT BTCUSDT on Bybit\nPnL: +1 USDT")
        self.assertEqual(telegram.with_account("SM7X daily summary for 2026-12-04 (WEEX)", "  Weex   bot "),
                         "SM7X · Weex bot daily summary for 2026-12-04 (WEEX)")
        self.assertEqual(telegram.with_account("SM7X opened LONG X", ""), "SM7X opened LONG X")
        self.assertEqual(telegram.with_account("SM7X opened LONG X", None), "SM7X opened LONG X")

    def test_trade_without_exchange_keeps_old_text(self):
        self.assertEqual(telegram.opened_text(trade(None)).splitlines()[0], "SM7X opened LONG BTCUSDT")


if __name__ == "__main__":
    unittest.main()
