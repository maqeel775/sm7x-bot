import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app import plan_admin, subscriptions
from app.bot.engine import Engine
from app.database import Base
from app.exchanges.registry import CLIENTS
from app.models import Bot, BotEvent, BotTrade, ExchangeConnection, Subscription, User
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
    def balance(self, equity, connected=True):
        connection = SimpleNamespace(exchange_name="Bybit") if connected else None
        return patch("app.routers.subscription.account_balance", return_value=(connection, equity, None))

    def test_plans_are_offered_for_the_connected_balance(self):
        with self.balance(18_000):
            data = get_subscription(self.user, self.db)
        plans = {p["id"]: p for p in data["plans"]}
        self.assertEqual(plans["week"]["price"], "Free")
        self.assertTrue(plans["week"]["eligible"])
        price = lambda tier: tuple(plans[f"{tier}_{p}"]["price"] for p in ("week", "2weeks", "month"))
        self.assertEqual(price("t2"), ("$20", "$35", "$55"))  # the cheapest plan is $20
        self.assertEqual(price("t5"), ("$25", "$45", "$69"))
        self.assertEqual(price("t25"), ("$49", "$89", "$135"))
        self.assertEqual(plans["t2_2weeks"]["days"], 14)
        self.assertEqual(plans["t2_week"]["name"], "$1,000 – $2,000 · 1 week")  # starts at the minimum
        self.assertEqual(plans["t5_month"]["name"], "Up to $5,000 · 1 month")
        paid = [p["usd"] for p in plans.values() if not p["trial"]]
        self.assertEqual(min(paid), 20)
        self.assertEqual(sorted(paid).count(20), 1)  # every other plan costs more than $20
        self.assertTrue(plans["t25_month"]["recommended"] and plans["t25_month"]["eligible"])
        self.assertFalse(plans["t10_month"]["eligible"])  # $10k limit is below this balance
        self.assertFalse(plans["vip_month"]["eligible"])  # only the tier of the balance (owner, 9 Dec)
        self.assertEqual([p["tier"] for p in plans.values() if p["eligible"] and not p["trial"]], ["t25"] * 3)
        self.assertEqual(data["account"]["recommended_tier"], "t25")
        self.assertIsNone(data["subscription"])

    def test_tiers_follow_the_balance(self):
        self.assertIsNone(subscriptions.tier_for(999))
        self.assertFalse(any(p["recommended"] for p in subscriptions.plan_list(equity=None)))
        self.assertEqual([subscriptions.tier_for(x) for x in (1_000, 2_000, 2_001, 5_000, 5_001, 10_000, 10_001, 50_000, 100_001)],
                         ["t2", "t2", "t5", "t5", "t10", "t10", "t25", "t50", "vip"])

    def test_free_week_needs_an_exchange_and_the_minimum_balance(self):
        with self.balance(None, connected=False), self.assertRaises(HTTPException) as refused:
            subscribe(SubscribeRequest(plan="week"), self.user, self.db)
        self.assertEqual(refused.exception.detail, subscriptions.NO_EXCHANGE)
        with self.balance(850), self.assertRaises(HTTPException) as refused:
            subscribe(SubscribeRequest(plan="week"), self.user, self.db)
        self.assertIn("at least $1,000", refused.exception.detail)
        self.assertIsNone(subscriptions.current(self.db, 1))

    def test_subscribing_to_the_free_week_ends_at_utc_midnight_after_seven_days(self):
        with self.balance(8_000):
            data = subscribe(SubscribeRequest(plan="week"), self.user, self.db)["subscription"]
        self.assertTrue(data["active"])
        self.assertEqual((data["name"], data["max_balance"]), ("Free week", None))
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
        self.assertEqual(ends["t10_month"], datetime(2026, 12, 25, tzinfo=timezone.utc))

    def test_unknown_and_too_small_plans_are_refused(self):
        for plan, text in (("year", "Unknown plan"), ("t10_month", "your plan is Up to $25,000"),
                           ("vip_week", "your plan is Up to $25,000")):
            with self.subTest(plan=plan), self.balance(18_000), self.assertRaises(HTTPException) as refused:
                subscribe(SubscribeRequest(plan=plan), self.user, self.db)
            self.assertEqual(refused.exception.status_code, 400)
            self.assertIn(text, refused.exception.detail)
        self.assertIsNone(subscriptions.current(self.db, 1))

    def test_a_user_whose_plan_ended_renews_a_paid_plan_without_paying(self):
        # Owner, 9 Dec 2026: no payment yet, so a user whose plan ended activates one himself.
        self.db.add(Subscription(user_id=1, plan="week", started_at=self.now - timedelta(days=8),
                                 expires_at=self.now - timedelta(hours=9)))
        self.db.add(BotTrade(user_id=1, exchange_name="Bybit", network="demo trading", symbol="ETHUSDT", side="Buy",
                             qty=1.0, leverage=15, margin=1.0, entry_price=1.0, take_profit=1.1, stop_loss=0.9,
                             status="closed", order_link_id="t-1", opened_at=self.now, signal={}))
        self.db.commit()
        with self.balance(48_000):
            data = subscribe(SubscribeRequest(plan="t50_month"), self.user, self.db)
            self.assertEqual(data["subscription"]["plan"], "t50_month")
            self.assertTrue(data["subscription"]["active"])
            self.assertEqual(data["subscription"]["max_balance"], 50_000)
            length = data["subscription"]["expires_at"] - data["subscription"]["started_at"]
            self.assertGreaterEqual(length, timedelta(days=30))
            self.assertLess(length, timedelta(days=31))
            with self.assertRaises(HTTPException) as again:  # one plan at a time: renew when it ends
                subscribe(SubscribeRequest(plan="vip_week"), self.user, self.db)
            self.assertEqual(again.exception.status_code, 409)
        self.assertEqual(self.db.query(Subscription).count(), 1)
        with patch.object(CLIENTS["Bybit"], "ensure_margin_mode"), \
                patch.object(CLIENTS["Bybit"], "trading_balance", return_value=(48_000, 48_000)), \
                patch("app.routers.bot.decrypt", side_effect=lambda x: x):
            self.connect_row(1)
            self.assertEqual(start_bot(self.user, self.db)["status"], "running")

    def test_free_week_only_before_the_bot_has_traded(self):
        with self.balance(8_000):
            subscribe(SubscribeRequest(plan="week"), self.user, self.db)
            with self.assertRaises(HTTPException) as again:
                subscribe(SubscribeRequest(plan="week"), self.user, self.db)
            self.assertEqual(again.exception.status_code, 409)
            row = subscriptions.current(self.db, 1)
            row.expires_at = self.now - timedelta(minutes=1)
            self.db.add(BotTrade(user_id=1, exchange_name="Bybit", network="demo trading", symbol="ETHUSDT", side="Buy",
                                 qty=1.0, leverage=15, margin=1.0, entry_price=1.0, take_profit=1.1, stop_loss=0.9,
                                 status="closed", order_link_id="t-1", opened_at=self.now, signal={}))
            self.db.commit()
            with self.assertRaises(HTTPException) as used:
                subscribe(SubscribeRequest(plan="week"), self.user, self.db)
        self.assertEqual(used.exception.detail, subscriptions.TRIAL_USED)

    # ---- gates -------------------------------------------------------------------
    def test_connecting_an_exchange_no_longer_needs_a_plan(self):
        request = ExchangeConnectRequest(exchange_name="Bybit", api_key="key", api_secret="secret")
        info = SimpleNamespace(can_withdraw=False, can_transfer=False, can_trade=True, expires_at=None)
        with patch.object(CLIENTS["Bybit"], "check_key", return_value=info), \
                patch("app.routers.exchanges.encrypt", side_effect=lambda x: "enc"):
            saved = connect_exchange(request, self.user, self.db)
        self.assertEqual(saved.exchange_name, "Bybit")
        self.assertIsNone(subscriptions.current(self.db, 1))

    def test_starting_the_bot_needs_an_active_plan(self):
        self.connect_row(1)
        with self.assertRaises(HTTPException) as refused:
            start_bot(self.user, self.db)
        self.assertEqual((refused.exception.status_code, refused.exception.detail), (403, subscriptions.NO_PLAN))
        self.db.add(Subscription(user_id=1, plan="week", started_at=self.now - timedelta(days=8),
                                 expires_at=self.now - timedelta(days=1)))
        self.db.commit()
        with self.assertRaises(HTTPException) as refused:
            start_bot(self.user, self.db)
        self.assertEqual(refused.exception.status_code, 403)
        self.assertEqual(refused.exception.detail, subscriptions.PLAN_ENDED)

    # ---- balance limit -----------------------------------------------------------
    def test_paid_plan_caps_the_balance_and_flags_it(self):
        self.db.add(Subscription(user_id=1, plan="t10_month", started_at=self.now, expires_at=self.now + timedelta(days=30)))
        self.db.commit()
        self.assertEqual(subscriptions.balance_cap(self.db, 1), 10_000)
        with self.balance(40_000):
            self.assertTrue(get_subscription(self.user, self.db)["account"]["over_limit"])
        row = subscriptions.current(self.db, 1)
        row.plan = "week"
        self.db.commit()
        self.assertIsNone(subscriptions.balance_cap(self.db, 1))  # the free week has no limit
        self.assertIsNone(subscriptions.balance_cap(self.db, 2))  # no plan

    def test_admin_grant_starts_now_or_extends_an_active_plan(self):
        utc = timezone.utc
        now = datetime(2026, 12, 8, 15, 0, tzinfo=utc)
        row = plan_admin.grant(self.db, 1, "t25_month", now=now)
        self.assertEqual((row.plan, subscriptions.aware(row.expires_at)), ("t25_month", datetime(2027, 1, 8, tzinfo=utc)))
        row = plan_admin.grant(self.db, 1, "t25_month", 7, now=now)
        self.assertEqual(subscriptions.aware(row.expires_at), datetime(2027, 1, 15, tzinfo=utc))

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
