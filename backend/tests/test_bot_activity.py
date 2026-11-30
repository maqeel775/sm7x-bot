"""The Bot page's activity panel: market reviews and the next one, with no strategy details."""
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

from app.routers.bot import REVIEW_MS, _activity

NOW = datetime(2026, 11, 30, 12, 20, tzinfo=timezone.utc)
C8 = int(datetime(2026, 11, 30, 4, tzinfo=timezone.utc).timestamp() * 1000)   # candle 04:00-08:00
C12 = C8 + REVIEW_MS                                                             # candle 08:00-12:00


class ActivityTests(unittest.TestCase):
    def db(self, events, opened):
        db = Mock()
        db.execute.return_value.all.return_value = events
        db.scalars.return_value.all.return_value = opened
        return db

    def test_reviews_grouped_by_candle_with_markets_and_new_trades(self):
        events = [  # newest first, as queried; restarts repeat a candle, old events lack "markets"
            ("Breakout 4h scan: 60 coins read, 1 signal(s): AUSDT Buy.", {"candle_start": C12, "markets": 60}),
            ("Trend 4h scan: 60 coins read, 0 signal(s).", {"candle_start": C12, "markets": 60}),
            ("Trend 4h scan: 30 coins read, 0 signal(s).", {"candle_start": C8}),
            ("Trend 4h scan: 30 coins read, 0 signal(s).", {"candle_start": C8}),
        ]
        opened = [datetime(2026, 11, 30, 12, 0, 20), datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc)]
        out = _activity(self.db(events, opened), 7, "Bybit", Mock(), NOW)
        self.assertEqual([(r["at"].hour, r["markets"], r["new_trades"]) for r in out["reviews"]],
                         [(12, 60, 1), (8, 30, 0)])
        self.assertEqual(out["next_review_at"], datetime(2026, 11, 30, 16, tzinfo=timezone.utc))
        text = repr(out)
        for secret in ("Breakout", "Trend", "signal", "AUSDT", "Supertrend"):
            self.assertNotIn(secret, text)

    def test_no_reviews_yet(self):
        out = _activity(self.db([], []), 7, "WEEX", Mock(), NOW)
        self.assertEqual(out["reviews"], [])
        self.assertEqual(out["next_review_at"] - NOW, timedelta(hours=3, minutes=40))


if __name__ == "__main__":
    unittest.main()
