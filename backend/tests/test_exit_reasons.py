import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.bot import exit_reasons
from app.bot.engine import Engine
from app.database import Base
from app.models import BotTrade, User


def trade(venue, side, entry, tp, sl, exit_price, **signal):
    return SimpleNamespace(exchange_name=venue, side=side, entry_price=entry, take_profit=tp,
                           stop_loss=sl, exit_price=exit_price, signal=signal)


class InferExitReasonTests(unittest.TestCase):
    def test_bingx_short_stop_that_slipped_past_the_trigger(self):
        # Real case: ACEUSDT short, stop 0.06892, market stop filled at 0.06901.
        t = trade("BingX", "Sell", 0.06829, 0.06795, 0.06892, 0.06901)
        self.assertEqual(Engine.exit_reason(t), "stop_loss")

    def test_weex_short_stop(self):
        t = trade("WEEX", "Sell", 0.07409, 0.07360, 0.07470, 0.07479965)
        self.assertEqual(Engine.exit_reason(t), "stop_loss")

    def test_take_profit_on_both_sides_including_a_better_fill(self):
        self.assertEqual(Engine.exit_reason(trade("BingX", "Buy", 100, 102, 99, 102.05)), "take_profit")
        self.assertEqual(Engine.exit_reason(trade("WEEX", "Sell", 100, 98, 101, 97.9)), "take_profit")

    def test_long_stop(self):
        self.assertEqual(Engine.exit_reason(trade("WEEX", "Buy", 100, 102, 99, 98.7)), "stop_loss")

    def test_close_between_targets_stays_unknown_per_venue(self):
        self.assertEqual(Engine.exit_reason(trade("BingX", "Buy", 100, 102, 99, 100.6)), "closed_on_exchange")
        self.assertEqual(Engine.exit_reason(trade("Bybit", "Buy", 100, 102, 99, 100.6)), "closed_on_bybit")
        self.assertEqual(Engine.exit_reason(trade("WEEX", "Buy", 100, 102, 99, None)), "closed_on_exchange")

    def test_trailing_and_floating_target(self):
        self.assertEqual(Engine.exit_reason(trade("BingX", "Buy", 100, 102, 99, 101, trailing={"x": 1})), "trailing_stop")
        t = trade("BingX", "Buy", 100, 102, 99, 102.5, trailing={"x": 1}, floating_tp=True)
        self.assertEqual(Engine.exit_reason(t), "trailing_stop")


class RelabelTests(unittest.TestCase):
    def test_old_closed_on_exchange_rows_get_their_reason(self):
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        self.addCleanup(engine.dispose)
        now = datetime.now(timezone.utc)
        with Session(engine) as db:
            db.add(User(id=1, account_id="SM7X-T1", name="u", email="u@x.com", password_hash="x"))
            rows = [("BingX", 0.06901, "closed_on_exchange"), ("WEEX", 0.06790, "closed_on_exchange"),
                    ("BingX", 0.06820, "closed_on_exchange"), ("BingX", 0.06901, "time_limit")]
            for i, (venue, exit_price, reason) in enumerate(rows):
                db.add(BotTrade(user_id=1, exchange_name=venue, network="demo trading", symbol="ACEUSDT",
                                side="Sell", qty=1, leverage=1, margin=1, entry_price=0.06829,
                                take_profit=0.06795, stop_loss=0.06892, exit_price=exit_price,
                                status="closed", exit_reason=reason, order_link_id=f"l{i}",
                                signal={}, opened_at=now, closed_at=now))
            db.commit()
            self.assertEqual(exit_reasons.relabel_unknown_closes(db), 2)
            db.commit()
            got = [t.exit_reason for t in db.query(BotTrade).order_by(BotTrade.id)]
        self.assertEqual(got, ["stop_loss", "take_profit", "closed_on_exchange", "time_limit"])


if __name__ == "__main__":
    unittest.main()
