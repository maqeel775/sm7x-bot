"""Main strategy skips perp-spot gaps wider than BOT_MAX_REFERENCE_GAP_PERCENT."""
import unittest
from unittest.mock import Mock, patch

from app.bot import strategy
from app.bot.engine import Engine
from app.config import settings


class ReferenceGapTests(unittest.TestCase):
    def test_gap_uses_the_signal_prices(self):
        # Buy: perp bid 100 -> spot bid 101.4 = 1.4%; Sell: perp ask 103 -> spot ask 100.5 = ~2.43%
        self.assertAlmostEqual(strategy.reference_gap_percent("Buy", (101.4, 101.5), (100, 100.1)), 1.4)
        self.assertAlmostEqual(strategy.reference_gap_percent("Sell", (100.4, 100.5), (102.9, 103)), 2.5 / 103 * 100)

    def scan(self, max_gap, min_turnover=0, turnover=1):
        client = Mock()
        client.quote_maps.return_value = (
            {"NEAR": (101.4, 101.5), "FAR": (103.0, 103.1)},   # spot
            {"NEAR": (100.0, 100.1), "FAR": (100.0, 100.1)})   # perp: 1.4% and 3% below spot
        client.candles.return_value = [[i, 100, 101, 99, 100, 10] for i in range(30)]
        engine = Engine(client=client, venue_name="WEEX")
        engine.universe = [dict(symbol=s, turnover=turnover) for s in ("NEAR", "FAR")]
        db = Mock()
        with patch.object(settings, "bot_strategy", "perp_spot_reference"), \
                patch.object(settings, "bot_max_reference_gap_percent", max_gap), \
                patch.object(settings, "bot_min_turnover_usdt", min_turnover), \
                patch.object(engine, "refresh_market"), patch.object(engine, "site", return_value="demo trading"):
            signals = engine.scan(db, 29)
        return signals, db.add.call_args.args[0].data["skipped_candidates"]

    def test_wide_gap_is_skipped_before_candles_are_read(self):
        signals, skipped = self.scan(1.5)
        self.assertEqual([s.symbol for s in signals], ["NEAR"])
        self.assertEqual([(s["symbol"], s["reason"]) for s in skipped], [("FAR", "reference_gap_too_wide")])
        self.assertAlmostEqual(skipped[0]["gap_percent"], 3.0)

    def test_low_volume_coins_are_skipped(self):
        signals, skipped = self.scan(0, min_turnover=5_000_000, turnover=4_999_999)
        self.assertEqual(signals, [])
        self.assertEqual({s["reason"] for s in skipped}, {"low_volume"})
        signals, _ = self.scan(0, min_turnover=5_000_000, turnover=5_000_000)
        self.assertEqual(len(signals), 2)

    def test_zero_disables_the_limit(self):
        signals, skipped = self.scan(0)
        self.assertEqual(sorted(s.symbol for s in signals), ["FAR", "NEAR"])
        self.assertEqual(skipped, [])


if __name__ == "__main__":
    unittest.main()
