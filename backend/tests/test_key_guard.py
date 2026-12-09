"""One exchange API key can be connected to one SM7X account only (owner, 9 Dec 2026)."""

import unittest
from datetime import datetime, timedelta, timezone
from dataclasses import replace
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
from app.exchanges import bybit
from app.exchanges.base import KeyInfo
from app.exchanges.registry import CLIENTS
from app.models import ExchangeConnection, Subscription, User
from app.routers.bot import start_bot
from app.routers.exchanges import connect_exchange
from app.schemas.exchange import ExchangeConnectRequest

INFO = KeyInfo(can_trade=True, can_withdraw=False, can_transfer=False, expires_at=None)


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

    def connect(self, uid, key, venue="Bybit", account=None):
        extra = {"passphrase": "pass", "transfers_disabled": True} if venue == "WEEX" else {}
        request = ExchangeConnectRequest(exchange_name=venue, api_key=key, api_secret="secret", **extra)
        info = replace(INFO, account_uid=account)
        with patch.object(CLIENTS[venue], "check_key", return_value=info) as checked:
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


    # ---- the same exchange account with another key (UID) -----------------------------
    def test_another_key_of_a_connected_exchange_account_is_refused(self):
        saved, _ = self.connect(1, "KEY-AAA", account="603570290")
        self.assertEqual(saved.account_uid, "603570290")
        with self.assertRaises(HTTPException) as refused:
            self.connect(2, "KEY-NEW", account="603570290")
        self.assertEqual((refused.exception.status_code, refused.exception.detail), (409, key_guard.ACCOUNT_IN_USE))
        self.assertEqual(self.connect(2, "KEY-OTHER", account="111")[0].account_uid, "111")  # another account is fine
        self.assertEqual(self.connect(3, "KEY-X", venue="BingX", account="603570290")[0].user_id, 3)  # other exchange

    def test_weex_has_no_uid_so_only_the_key_is_compared(self):
        self.connect(1, "KEY-AAA", venue="WEEX")
        self.assertIsNone(self.connect(2, "KEY-BBB", venue="WEEX")[0].account_uid)

    def test_start_looks_up_a_missing_uid_and_refuses_an_account_connected_first_elsewhere(self):
        for uid, key in ((1, "KEY-AAA"), (2, "KEY-BBB")):
            self.db.add(ExchangeConnection(user_id=uid, exchange_name="Bybit", api_key_hint=key[-4:],
                                           api_key_encrypted=encrypt(key), api_secret_encrypted=encrypt("s"),
                                           verified_at=self.now, account_uid="777" if uid == 1 else None))
            self.db.add(Subscription(user_id=uid, plan="t50_month", started_at=self.now,
                                     expires_at=self.now + timedelta(days=30)))
        self.db.commit()
        with patch.object(CLIENTS["Bybit"], "account_uid", return_value="777") as looked_up, \
                self.assertRaises(HTTPException) as refused:
            start_bot(SimpleNamespace(id=2), self.db)
        looked_up.assert_called_once_with("KEY-BBB", "s")
        self.assertEqual(refused.exception.detail, key_guard.KEY_SHARED)

    def test_bybit_reads_the_user_id_of_the_key(self):
        base = {"readOnly": 0, "permissions": {"ContractTrade": ["Order"]}, "expiredAt": ""}
        self.assertEqual(bybit._key_info({**base, "userID": 603570290}).account_uid, "603570290")
        self.assertIsNone(bybit._key_info({**base, "userID": 0}).account_uid)
        self.assertIsNone(bybit._key_info(base).account_uid)


if __name__ == "__main__":
    unittest.main()
