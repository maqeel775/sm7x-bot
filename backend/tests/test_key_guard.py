"""One exchange API key can be connected to one SM7X account only (owner, 9 Dec 2026)."""

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from cryptography.fernet import Fernet
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import key_guard
from app.config import settings
from app.crypto import encrypt
from app.database import Base
from app.exchanges.registry import CLIENTS
from app.models import ExchangeConnection, Subscription, User
from app.routers.bot import start_bot
from app.routers.exchanges import connect_exchange
from app.schemas.exchange import ExchangeConnectRequest

INFO = SimpleNamespace(can_withdraw=False, can_transfer=False, can_trade=True, expires_at=None)


class KeyGuardTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(settings, "exchange_encryption_key", Fernet.generate_key().decode())
        patcher.start()
        self.addCleanup(patcher.stop)
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        self.db = Session(engine)
        self.addCleanup(engine.dispose)
        self.addCleanup(self.db.close)
        self.now = datetime.now(timezone.utc)
        for uid in (1, 2, 3):
            self.db.add(User(id=uid, account_id=f"SM7X-K{uid}", name=f"u{uid}", email=f"u{uid}@x.com", password_hash="x"))
        self.db.commit()

    def connect(self, uid, key, venue="Bybit"):
        request = ExchangeConnectRequest(exchange_name=venue, api_key=key, api_secret="secret")
        with patch.object(CLIENTS[venue], "check_key", return_value=INFO) as checked:
            saved = connect_exchange(request, SimpleNamespace(id=uid), self.db)
        return saved, checked

    def test_a_key_connected_to_one_account_is_refused_for_another(self):
        self.connect(1, "KEY-AAA")
        with self.assertRaises(HTTPException) as refused:
            self.connect(2, "KEY-AAA")
        self.assertEqual((refused.exception.status_code, refused.exception.detail), (409, key_guard.KEY_IN_USE))
        self.assertEqual(self.db.query(ExchangeConnection).filter_by(user_id=2).count(), 0)

    def test_the_key_is_refused_before_the_exchange_is_asked(self):
        self.connect(1, "KEY-AAA")
        request = ExchangeConnectRequest(exchange_name="Bybit", api_key=" KEY-AAA ", api_secret="other")
        with patch.object(CLIENTS["Bybit"], "check_key", return_value=INFO) as checked, self.assertRaises(HTTPException):
            connect_exchange(request, SimpleNamespace(id=2), self.db)
        checked.assert_not_called()

    def test_other_keys_and_other_exchanges_still_connect(self):
        self.connect(1, "KEY-AAA")
        self.assertEqual(self.connect(2, "KEY-BBB")[0].user_id, 2)
        self.assertEqual(self.connect(3, "KEY-AAA", venue="BingX")[0].exchange_name, "BingX")

    def test_the_same_account_can_connect_its_key_again_after_disconnecting(self):
        saved, _ = self.connect(1, "KEY-AAA")
        self.db.delete(saved)
        self.db.commit()
        self.assertEqual(self.connect(1, "KEY-AAA")[0].user_id, 1)

    def test_a_key_is_free_again_once_the_other_account_disconnects(self):
        saved, _ = self.connect(1, "KEY-AAA")
        self.db.delete(saved)
        self.db.commit()
        self.assertEqual(self.connect(2, "KEY-AAA")[0].user_id, 2)

    def test_an_already_shared_key_only_starts_on_the_account_that_connected_it_first(self):
        # Rows saved before this check existed can share a key (like users 7 and 23).
        for uid in (1, 2):
            self.db.add(ExchangeConnection(user_id=uid, exchange_name="Bybit", api_key_hint="-AAA",
                                           api_key_encrypted=encrypt("KEY-AAA"), api_secret_encrypted=encrypt("s"),
                                           verified_at=self.now))
            self.db.add(Subscription(user_id=uid, plan="t50_month", started_at=self.now,
                                     expires_at=self.now + timedelta(days=30)))
        self.db.commit()
        with self.assertRaises(HTTPException) as refused:
            start_bot(SimpleNamespace(id=2), self.db)
        self.assertEqual((refused.exception.status_code, refused.exception.detail), (409, key_guard.KEY_SHARED))
        with patch.object(CLIENTS["Bybit"], "ensure_margin_mode"), \
                patch.object(CLIENTS["Bybit"], "trading_balance", return_value=(40_000, 40_000)):
            self.assertEqual(start_bot(SimpleNamespace(id=1), self.db)["status"], "running")


if __name__ == "__main__":
    unittest.main()
