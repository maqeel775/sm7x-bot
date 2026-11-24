import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app import subscriptions
from app.bot.engine import Engine
from app.database import Base
from app.exchanges.registry import CLIENTS
from app.models import Bot, BotEvent, ExchangeConnection, Subscription, User
from app.routers.bot import start_bot
from app.routers.exchanges import connect_exchange
from app.routers.subscription import SubscribeRequest, get_subscription, subscribe
from app.schemas.exchange import ExchangeConnectRequest


class SubscriptionTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        self.db = Session(engine)
        self.addCleanup(engine.dispose)
        self.addCleanup(self.db.close)
        self.now = datetime.now(timezone.utc)
        for uid in (1, 2, 3):
            self.db.add(User(id=uid, account_id=f"SM7X-TEST{uid}", name=f"u{uid}", email=f"u{uid}@x.com",
                             password_hash="x"))
        self.db.commit()
        self.user = SimpleNamespace(id=1)

    def connect_row(self, uid, venue="Bybit"):
        self.db.add(ExchangeConnection(user_id=uid, exchange_name=venue, api_key_hint="demo",
                                       api_key_encrypted="x", api_secret_encrypted="y", verified_at=self.now))
        self.db.commit()

    # ---- plans and subscribing ---------------------------------------------------
    def test_lists_plans_with_only_one_week_available(self):
        data = get_subscription(self.user, self.db)
        self.assertEqual([(p["id"], p["available"]) for p in data["plans"]],
                         [("week", True), ("two_weeks", False), ("month", False)])
        self.assertIsNone(data["subscription"])

    def test_subscribing_to_a_week_ends_at_utc_midnight_after_seven_days(self):
        data = subscribe(SubscribeRequest(plan="week"), self.user, self.db)["subscription"]
        self.assertTrue(data["active"])
        self.assertEqual(data["name"], "1 week")
        end = data["expires_at"].astimezone(timezone.utc)
        self.assertEqual((end.hour, end.minute, end.second, end.microsecond), (0, 0, 0, 0))
        length = end - data["started_at"]
        self.assertGreaterEqual(length, timedelta(days=7))
        self.assertLess(length, timedelta(days=8))

    def test_plan_end_is_the_first_utc_midnight_on_or_after_the_full_length(self):
        utc = timezone.utc
        self.assertEqual(subscriptions.plan_end(datetime(2026, 11, 24, 16, 57, tzinfo=utc), 7),
                         datetime(2026, 12, 2, tzinfo=utc))
        self.assertEqual(subscriptions.plan_end(datetime(2026, 11, 24, 0, 0, tzinfo=utc), 7),
                         datetime(2026, 12, 1, tzinfo=utc))
        # 23:59 in Pakistan (UTC+5) is 18:59 UTC the same day.
        pkt = timezone(timedelta(hours=5))
        self.assertEqual(subscriptions.plan_end(datetime(2026, 11, 24, 23, 59, tzinfo=pkt), 7),
                         datetime(2026, 12, 2, tzinfo=utc))

    def test_plan_list_shows_the_exact_end_before_subscribing(self):
        now = datetime(2026, 11, 24, 16, 57, tzinfo=timezone.utc)
        ends = {p["id"]: p["ends_at"] for p in subscriptions.plan_list(now)}
        self.assertEqual(ends["week"], datetime(2026, 12, 2, tzinfo=timezone.utc))

    def test_coming_soon_and_unknown_plans_are_refused(self):
        for plan, text in (("two_weeks", "2 weeks plan is coming soon"), ("month", "1 month plan is coming soon"),
                           ("year", "Unknown plan")):
            with self.subTest(plan=plan), self.assertRaises(HTTPException) as refused:
                subscribe(SubscribeRequest(plan=plan), self.user, self.db)
            self.assertEqual(refused.exception.status_code, 400)
            self.assertIn(text, refused.exception.detail)
        self.assertIsNone(subscriptions.current(self.db, 1))

    def test_cannot_subscribe_again_while_active_but_can_renew_after_expiry(self):
        subscribe(SubscribeRequest(plan="week"), self.user, self.db)
        with self.assertRaises(HTTPException) as again:
            subscribe(SubscribeRequest(plan="week"), self.user, self.db)
        self.assertEqual(again.exception.status_code, 409)
        row = subscriptions.current(self.db, 1)
        row.expires_at = self.now - timedelta(minutes=1)
        self.db.commit()
        renewed = subscribe(SubscribeRequest(plan="week"), self.user, self.db)["subscription"]
        self.assertTrue(renewed["active"])
        self.assertEqual(len(self.db.scalars(select(Subscription)).all()), 1)

    # ---- gates -------------------------------------------------------------------
    def test_connecting_an_exchange_needs_an_active_plan(self):
        request = ExchangeConnectRequest(exchange_name="Bybit", api_key="key", api_secret="secret")
        with self.assertRaises(HTTPException) as refused:
            connect_exchange(request, self.user, self.db)
        self.assertEqual(refused.exception.status_code, 403)
        self.assertEqual(refused.exception.detail, subscriptions.NO_PLAN)

    def test_starting_the_bot_needs_an_active_plan(self):
        self.connect_row(1)
        self.db.add(Subscription(user_id=1, plan="week", started_at=self.now - timedelta(days=8),
                                 expires_at=self.now - timedelta(days=1)))
        self.db.commit()
        with self.assertRaises(HTTPException) as refused:
            start_bot(self.user, self.db)
        self.assertEqual(refused.exception.status_code, 403)
        self.assertEqual(refused.exception.detail, subscriptions.PLAN_ENDED)

    # ---- existing users ------------------------------------------------------------
    def test_users_connected_before_plans_get_one_week_once(self):
        self.connect_row(1)
        self.connect_row(2, "BingX")
        self.db.add(Subscription(user_id=2, plan="week", started_at=self.now - timedelta(days=9),
                                 expires_at=self.now - timedelta(days=2)))
        self.db.commit()
        self.assertEqual(subscriptions.grant_existing(self.db, now=self.now), 1)
        self.db.commit()
        granted = subscriptions.current(self.db, 1)
        self.assertTrue(subscriptions.is_active(granted))
        self.assertEqual(subscriptions.aware(granted.expires_at), subscriptions.plan_end(self.now, 7))
        # An expired user keeps the expired plan; user 3 has no exchange and gets nothing.
        self.assertFalse(subscriptions.is_active(subscriptions.current(self.db, 2)))
        self.assertIsNone(subscriptions.current(self.db, 3))
        self.assertEqual(subscriptions.grant_existing(self.db, now=self.now), 0)

    # ---- expiry in the worker ---------------------------------------------------------
    def worker(self, venue="Bybit"):
        engine = Engine(client=CLIENTS[venue], venue_name=venue, tg=Mock(), session_factory=lambda: Session(self.db.bind))
        engine.tg.configured.return_value = False
        return engine

    def test_expired_plan_stops_the_bot_and_closes_positions(self):
        self.connect_row(1)
        self.db.add(Subscription(user_id=1, plan="week", started_at=self.now - timedelta(days=7, minutes=1),
                                 expires_at=self.now - timedelta(minutes=1)))
        self.db.add(Bot(user_id=1, status="running"))
        self.db.commit()
        engine = self.worker()
        opened = []
        with patch.object(engine, "manage"), patch.object(engine, "scan", return_value=["signal"]), \
             patch.object(engine, "open_trades", side_effect=lambda db, bot, sig: opened.append(bot.user_id)), \
             patch.object(engine, "daily_summary"), patch.object(engine, "retry_settlement"), \
             patch.object(engine, "poll_telegram"):
            engine.cycle()
        bot = self.db.scalar(select(Bot).where(Bot.user_id == 1))
        self.db.refresh(bot)
        self.assertEqual((bot.status, bot.close_positions), ("stopping", True))
        self.assertEqual(opened, [])
        event = self.db.scalar(select(BotEvent).where(BotEvent.kind == "plan_expired"))
        self.assertIn("Plan ended: the bot on Bybit stopped", event.message)

    def test_active_plan_keeps_the_bot_running(self):
        self.connect_row(1)
        self.db.add(Subscription(user_id=1, plan="week", started_at=self.now, expires_at=self.now + timedelta(days=7)))
        self.db.add(Bot(user_id=1, status="running"))
        self.db.commit()
        engine = self.worker()
        with patch.object(engine, "manage"), patch.object(engine, "scan", return_value=[]), \
             patch.object(engine, "daily_summary"), patch.object(engine, "retry_settlement"), \
             patch.object(engine, "poll_telegram"):
            engine.cycle()
        bot = self.db.scalar(select(Bot).where(Bot.user_id == 1))
        self.db.refresh(bot)
        self.assertEqual(bot.status, "running")


if __name__ == "__main__":
    unittest.main()
