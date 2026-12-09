import base64
import hashlib
import hmac
import json
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.bot.engine import Engine
from app.bot.statistics import daily_stats
from app.database import Base
from app.exchanges.base import ExchangeError, KeyInfo
from app.exchanges.bingx import BingX
from app.exchanges.registry import CLIENTS
from app.exchanges.weex import Weex
from app.models import Bot, BotTrade, ExchangeConnection, Subscription
from app.routers.bot import position_chart, trade_history
from app.routers.exchanges import connect_exchange, disconnect_exchange
from app.schemas.exchange import ExchangeConnectRequest


class SignedDemoTests(unittest.TestCase):
    def test_bingx_uses_remaining_capacity_for_selected_side_and_leverage(self):
        client = BingX()
        row = dict(shortLeverage=15, maxPositionShortVal="5000", availableShortVal="4999.99",
                   availableShortVol="100", longLeverage=10, maxPositionLongVal=9000,
                   availableLongVal=9500, availableLongVol=120)
        with patch.object(client, "call", return_value=row):
            self.assertEqual(client.entry_capacity("", "", "LABUSDT", "Sell", 15), (100, 4999.99))
            self.assertEqual(client.entry_capacity("", "", "LABUSDT", "Buy", 10), (120, 9000))
            with self.assertRaises(ExchangeError):
                client.entry_capacity("", "", "LABUSDT", "Buy", 15)
            del row["availableShortVol"]
            with self.assertRaises(ExchangeError):
                client.entry_capacity("", "", "LABUSDT", "Sell", 15)

    @patch("app.exchanges.bingx.request_json")
    def test_bingx_connect_checks_numeric_permissions_then_vst_balance(self, transport):
        permissions = {"permissions": [2, "3"], "note": "demo", "ipAddresses": []}
        for reply in (permissions, {"code": 0, "data": permissions}):
            transport.reset_mock()
            transport.side_effect = [reply, {"code": 0, "data": [
                {"asset": "VST", "equity": "100", "availableMargin": "99"}]},
                {"code": 0, "data": {"uid": 39867089, "accountStatus": 0}}]
            self.assertEqual(BingX().check_key("key", "secret"), KeyInfo(True, False, False, None, "39867089"))
            self.assertEqual([urlsplit(c.args[1]).path for c in transport.call_args_list],
                             ["/openApi/v1/account/apiPermissions", "/openApi/swap/v3/user/balance",
                              "/openApi/account/v1/uid"])

    @patch("app.exchanges.bingx.request_json")
    def test_bingx_unsafe_missing_or_malformed_permissions(self, transport):
        for grants, expected in [([2], (False, False, False)), ([3], (False, False, False)),
                                 ([2, 3, 4], (True, False, True)), ([2, 3, 5], (True, True, False)),
                                 ([2, 3, 7], (True, False, True))]:
            transport.return_value = {"permissions": grants}
            self.assertEqual(BingX().check_key("key", "secret"), KeyInfo(*expected, None))
        for reply in ({}, [], {"permissions": [2, 3, 99]}, {"code": 100419, "permissions": [2, 3]}):
            transport.return_value = reply
            with self.assertRaises(ExchangeError) as rejected:
                BingX().check_key("key", "secret")
            self.assertNotIn("code None", str(rejected.exception))
        transport.return_value = {"permissions": [2, 3]}
        with self.assertRaises(ExchangeError):
            BingX().call("swap/v2/trade/order")

    @patch("app.exchanges.weex.request_json")
    def test_weex_entry_bracket_signature_and_reduce_only_exit(self, transport):
        client = Weex()
        transport.return_value = {"success": True, "orderId": "987"}
        secret = json.dumps(["api-secret", "passphrase"])
        self.assertEqual(client.open_limit("api-key", secret, "BTCUSDT", "Sell", "1", "100", "95", "102", "entry"), "987")
        _, url, method, headers, body = transport.call_args.args
        self.assertEqual(url, "https://api-sim.weex.com/capi/v3/order")
        signed_bytes = (headers["ACCESS-TIMESTAMP"] + method + "/capi/v3/order").encode() + body
        signature = base64.b64encode(hmac.digest(b"api-secret", signed_bytes, "sha256")).decode()
        self.assertEqual(headers["ACCESS-SIGN"], signature)
        params = json.loads(body)
        self.assertEqual((params["positionSide"], params["side"], params["timeInForce"],
                          params["tpTriggerPrice"], params["slTriggerPrice"]), ("SHORT", "SELL", "POST_ONLY", "95", "102"))
        client.close_market("api-key", secret, "BTCUSDT", "Sell", "1", "close")
        close = json.loads(transport.call_args.args[-1])
        self.assertEqual((close["side"], close["positionSide"], close["reduceOnly"]), ("BUY", "SHORT", True))

    @patch("app.exchanges.bingx.request_json")
    def test_bingx_vst_order_signature_bracket_and_close_in_both_modes(self, transport):
        client = BingX()
        for hedge in (True, False):
            with self.subTest(hedge=hedge):
                transport.side_effect = [
                    {"code": 0, "data": {"dualSidePosition": hedge}},
                    {"code": 0, "data": {"order": {"orderId": 987}}},
                ] * 2
                self.assertEqual(client.open_limit("api-key", "secret", "BTCUSDT", "Buy", ".1", "90", "100", "85", "entry"), "987")
                _, url, method, headers = transport.call_args.args
                self.assertEqual((urlsplit(url).hostname, method, headers["X-BX-APIKEY"]),
                                 ("open-api-vst.bingx.com", "POST", "api-key"))
                params = dict(parse_qsl(urlsplit(url).query))
                signature = params.pop("signature")
                raw = "&".join(f"{k}={params[k]}" for k in sorted(params))
                self.assertEqual(signature, hmac.new(b"secret", raw.encode(), hashlib.sha256).hexdigest())
                self.assertEqual(params["timeInForce"], "PostOnly")
                self.assertEqual(json.loads(params["stopLoss"])["stopPrice"], 85)
                self.assertEqual(json.loads(params["takeProfit"])["stopPrice"], 100)
                client.close_market("api-key", "secret", "BTCUSDT", "Buy", ".1", "close")
                close = dict(parse_qsl(urlsplit(transport.call_args.args[1]).query))
                self.assertEqual(close["side"], "SELL")
                self.assertEqual(close["positionSide"], "LONG" if hedge else "BOTH")
                self.assertEqual(close.get("reduceOnly"), None if hedge else "true")

    def test_weex_account_level_withdraw_flags_do_not_block_a_trading_key(self):
        # accountConfig flags describe the account, not the key, so they must not
        # reject a Read + Trade futures key.
        for withdraw, transfer in [(True, False), (False, True), (True, True)]:
            config = dict(canTrade=True, canWithdraw=withdraw, canTransfer=transfer)
            with patch.object(Weex, "call", side_effect=[config, [dict(asset="USDT", balance="100",
                              unrealizePnl="0", availableBalance="100")]]):
                self.assertEqual(Weex().check_key("key", "secret"), KeyInfo(True, False, False, None))

    def test_weex_key_without_futures_trading_is_read_only(self):
        with patch.object(Weex, "call", side_effect=[dict(canTrade=False, canWithdraw=True), []]):
            self.assertFalse(Weex().check_key("key", "secret").can_trade)

    def test_missing_permissions_cannot_be_treated_as_safe(self):
        with patch.object(BingX, "call", side_effect=[{"enableFutures": True}, []]), self.assertRaises(ExchangeError):
            BingX().check_key("key", "secret")
        with patch.object(Weex, "call", side_effect=[{"canTrade": "unknown", "canWithdraw": True}, []]), self.assertRaises(ExchangeError):
            Weex().check_key("key", "secret")

    def test_settlement_from_bingx_legacy_fills_with_fees_and_funding(self):
        client = BingX()
        def fake_call(path, params, **kwargs):
            if path.endswith("/order"):
                return {"order": {"time": 1000, "updateTime": 1200, "positionSide": "LONG",
                                  "side": "BUY" if params["orderId"] == "1" else "SELL"}}
            if path.endswith("/income"):
                return [{"income": "-0.5", "symbol": "BTC-USDT", "incomeType": "FUNDING_FEE"}]
            self.assertEqual((path, params["symbol"], params["pageIndex"]), ("swap/v2/trade/fillHistory", "BTC-USDT", 1))
            entry = dict(volume="2", price="100", currency="VST", orderId="1", commission="-0.10", filledTm=1100)
            exit_fill = dict(volume="2", price="102", currency="VST", orderId="2", commission="-0.20", filledTm=1800)
            hedge_entry = dict(exit_fill, orderId="3", side="SELL", positionSide="SHORT", price="90", filledTm=1400)
            return {"fill_orders": [entry] if params.get("orderId") else [entry, hedge_entry, exit_fill]}
        with patch.object(client, "call", side_effect=fake_call):
            result = client.trade_settlement("key", "secret", "BTCUSDT", "Buy", 2, "1", 1900, opened_ms=1100)
        self.assertAlmostEqual(result["pnl"], 3.2)
        self.assertEqual(result["exit_price"], 102)

    def test_vst_settlement_uses_execution_pnl_and_confirms_empty_funding(self):
        client = BingX()
        entry = dict(symbol="ACE-USDT", orderId="1", tradeId="10", filledTime="2026-11-24T22:53:00+08:00",
                     qty="2", price="100", commission="-0.1", commissionAsset="VST", side="SELL", positionSide="SHORT")
        exit_fill = dict(entry, orderId="2", tradeId="11", side="BUY", price="99",
                         filledTime="2026-11-24T22:54:00+08:00", realisedPNL="2.01")
        responses = [{"order": {"time": 1, "updateTime": 2}}, {"fill_history_orders": [entry]},
                     {"fill_history_orders": [entry, exit_fill]}, None, [{"time": 0, "incomeType": "TRANSFER"}]]
        with patch.object(client, "call", side_effect=responses):
            result = client.trade_settlement("key", "secret", "ACEUSDT", "Sell", 2, "1", 1795532057000, opened_ms=1)
        self.assertAlmostEqual(result["pnl"], 1.81)
        self.assertEqual(result["exit_price"], 99)

    def test_settlement_uses_the_quantity_the_exchange_filled(self):
        # BingX demo INJ: the bot asked for 110.58, the exchange filled 110 whole lots.
        client = BingX()
        entry = dict(symbol="INJ-USDT", orderId="1", tradeId="10", filledTime="2026-12-05T08:00:56+08:00",
                     qty="110", price="5.101", commission="-0.280531", commissionAsset="VST", side="SELL", positionSide="SHORT")
        exit_fill = dict(entry, orderId="2", tradeId="11", side="BUY", price="4.973",
                         filledTime="2026-12-05T08:06:50+08:00", commission="-0.273515", realisedPNL="14.032")
        responses = [{"order": {"time": 1, "updateTime": 2}}, {"fill_history_orders": [entry]},
                     {"fill_history_orders": [entry, exit_fill]}, None, [{"time": 0, "incomeType": "TRANSFER"}]]
        with patch.object(client, "call", side_effect=responses):
            result = client.trade_settlement("key", "secret", "INJUSDT", "Sell", 110.58, "1", 1796429300000, opened_ms=1)
        self.assertEqual(result["qty"], 110)
        self.assertAlmostEqual(result["pnl"], 13.477954)
        self.assertEqual(result["exit_price"], 4.973)

    def test_settlement_refuses_entry_fills_above_the_order(self):
        client = BingX()
        entry = dict(symbol="INJ-USDT", orderId="1", tradeId="10", filledTime="2026-12-05T08:00:56+08:00",
                     qty="111", price="5.1", commission="-0.1", commissionAsset="VST", side="SELL", positionSide="SHORT")
        with patch.object(client, "call", side_effect=[{"order": {"time": 1, "updateTime": 2}}, {"fill_history_orders": [entry]}]):
            self.assertIsNone(client.trade_settlement("key", "secret", "INJUSDT", "Sell", 110.58, "1", 1796429300000, opened_ms=1))

    def test_bingx_lot_step_uses_the_contract_size(self):
        from app.exchanges.bingx import lot_step
        self.assertEqual(lot_step(dict(quantityPrecision=3, size="1")), 1)
        self.assertEqual(lot_step(dict(quantityPrecision=1, size="0.1")), 0.1)
        self.assertEqual(lot_step(dict(quantityPrecision=2)), 0.01)

    def test_engine_keeps_the_filled_quantity_after_settlement(self):
        engine = Engine(client=SimpleNamespace(trade_settlement=lambda *a, **k: dict(
            qty=110, exit_price=4.973, closed_ms=1796429210000, reason=None, pnl=13.48, source="BingX")), venue_name="BingX")
        trade = SimpleNamespace(qty=110.58, side="Sell", symbol="INJUSDT", exit_reason="profit_target", signal={},
                                closed_at=datetime(2026, 12, 5, 0, 7, tzinfo=timezone.utc),
                                opened_at=datetime(2026, 12, 5, 0, 0, tzinfo=timezone.utc), order_id="1", order_link_id="x")
        with patch.object(engine, "order_ref", return_value="1"):
            self.assertTrue(engine.settle(trade, "key", "secret"))
        self.assertEqual((trade.qty, trade.pnl), (110, 13.48))

    def test_trailing_on_both_sides(self):
        for side, sign in (("Buy", 1), ("Sell", -1)):
            trade = SimpleNamespace(side=side, signal={"trailing": {"managed_by": "worker", "distance": 2, "active_price": 100}})
            self.assertFalse(Engine.worker_trail(trade, 100 - sign))
            self.assertFalse(Engine.worker_trail(trade, 100))
            self.assertFalse(Engine.worker_trail(trade, 100 + 4 * sign))
            self.assertFalse(Engine.worker_trail(trade, 100 + 3 * sign))
            self.assertEqual(trade.signal["trailing"]["trigger"], 100 + 2 * sign)
            self.assertTrue(Engine.worker_trail(trade, 100 + sign))


class VenueRoutingTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine)
        self.db = Session(engine)
        self.addCleanup(engine.dispose)
        self.addCleanup(self.db.close)
        self.now = datetime.now(timezone.utc)
        self.user = SimpleNamespace(id=1)

    def subscribe(self, user_id):
        self.db.add(Subscription(user_id=user_id, plan="week", started_at=self.now,
                                 expires_at=self.now + timedelta(days=7)))
        self.db.flush()

    def connect(self, user_id, venue):
        connection = ExchangeConnection(user_id=user_id, exchange_name=venue, api_key_hint="demo",
                                        api_key_encrypted="fixture", api_secret_encrypted="fixture", verified_at=self.now)
        self.db.add(connection)
        self.db.flush()
        return connection

    def trade(self, venue, pnl):
        self.db.add(BotTrade(user_id=1, exchange_name=venue, network="demo trading", symbol="BTCUSDT", side="Buy",
                             qty=1, leverage=5, margin=20, entry_price=100, take_profit=105, stop_loss=98, status="closed",
                             opened_at=self.now, closed_at=self.now, pnl=pnl, order_link_id=venue))
        self.db.flush()

    def test_chart_and_reporting_use_only_connection_venue(self):
        connection = self.connect(1, "BingX")
        self.trade("Bybit", 200)
        self.trade("WEEX", -40)
        for name, pnl in (("BingX", 0), ("WEEX", -40), ("Bybit", 200)):
            with self.subTest(name=name), patch.object(CLIENTS[name], "chart_candles", return_value=[{"close": 123}]) as candles:
                connection.exchange_name = name
                data = position_chart("15", self.user, self.db)
                self.assertEqual(data["candles"][0]["close"], 123)
                self.assertEqual(candles.call_args.args[0], "BTCUSDT")
                trades = trade_history(10, self.user, self.db)
                self.assertEqual({t["exchange_name"] for t in trades}, {name} if pnl else set())
                self.assertEqual(daily_stats(self.db, 1, exchange_name=name)["pnl"], pnl)
                if pnl:
                    self.assertEqual(data["trade"]["exchange_name"], name)
                else:
                    self.assertEqual((data["exchange_name"], data["trade"]), (name, None))

    def test_worker_only_calls_users_connected_to_its_venue(self):
        for uid, name in enumerate(CLIENTS, 1):
            self.connect(uid, name)
            self.subscribe(uid)
            self.db.add(Bot(user_id=uid, status="running"))
        self.db.commit()
        for uid, name in enumerate(CLIENTS, 1):
            engine = Engine(client=CLIENTS[name], venue_name=name, session_factory=lambda: Session(self.db.bind))
            managed, opened = [], []
            with patch.object(engine, "manage", side_effect=lambda db, bot: managed.append(bot.user_id)), \
                 patch.object(engine, "open_trades", side_effect=lambda db, bot, sig: opened.append(bot.user_id)), \
                 patch.object(engine, "scan", return_value=["signal"]), patch.object(engine, "daily_summary"), \
                 patch.object(engine, "retry_settlement"), patch.object(engine, "poll_telegram") as poll:
                engine.cycle()
                self.assertEqual((managed, opened), ([uid], [uid]))
                self.assertEqual(poll.call_count, int(name == "Bybit"))

    def test_weex_passphrase_packed_and_existing_connection_preserved(self):
        self.subscribe(1)
        req = ExchangeConnectRequest(exchange_name="WEEX", api_key="1234", api_secret="secret",
                                     passphrase="demo-pass", transfers_disabled=True)
        with patch.object(CLIENTS["WEEX"], "check_key", return_value=KeyInfo(True, False, False, None)) as verify, \
             patch("app.routers.exchanges.encrypt", return_value="ciphertext"):
            connection = connect_exchange(req, self.user, self.db)
            self.assertEqual(json.loads(verify.call_args.args[1]), ["secret", "demo-pass"])
            self.assertEqual(connection.api_secret_encrypted, "ciphertext")
            with self.assertRaises(HTTPException) as conflict:
                connect_exchange(req, self.user, self.db)
            self.assertEqual(conflict.exception.status_code, 409)
            self.db.add(Bot(user_id=1, status="running"))
            self.db.flush()
            with self.assertRaises(HTTPException) as busy:
                disconnect_exchange(connection.id, self.user, self.db)
            self.assertEqual(busy.exception.status_code, 409)
