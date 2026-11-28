"""WEEX simulation. Only public spot quotes use the production spot host."""
import base64
import hashlib
import hmac
import json
import math
import time
from urllib.parse import urlencode

from app.config import settings
from app.exchanges.base import ExchangeError, KeyInfo
from app.exchanges.demo import DemoPerpetual, accepted, permission, interval_name, order_state, quotes, request_json, safe_reason


class Weex(DemoPerpetual):
    NAME = "WEEX"
    host = "https://api-sim.weex.com"

    def call(self, path, params=None, *, auth=None, method="GET"):
        path = "/capi/v3/" + path
        body = None
        if method == "POST":
            body = json.dumps(params or {}, separators=(",", ":")).encode()
        elif params:
            path += "?" + urlencode(params)
        headers = {"Content-Type": "application/json"}
        if auth:
            key, packed = auth
            secret, passphrase = json.loads(packed)
            ts = str(time.time_ns() // 1_000_000)
            sig = hmac.digest(secret.encode(), (ts+method+path).encode()+(body or b""), hashlib.sha256)
            headers.update({"ACCESS-KEY": key, "ACCESS-PASSPHRASE": passphrase, "ACCESS-TIMESTAMP": ts,
                            "ACCESS-SIGN": base64.b64encode(sig).decode()})
        result = request_json(self.NAME, self.host + path, method, headers, body)
        if isinstance(result, dict) and (result.get("success") is False or
                str(result.get("code", "0")) not in ("00000", "0", "200", "200000")):
            reason = safe_reason(result.get("msg") or result.get("message"))
            detail = f": {reason}" if reason else ""
            code = result.get("errorCode") or result.get("code")
            raise ExchangeError(f"WEEX rejected the request ({code}){detail}.", code=code)
        return result

    def check_key(self, key, secret):
        info = self.call("account/accountConfig", auth=(key, secret))
        # accountConfig reports account-level capabilities: canWithdraw is true for
        # any WEEX account that can withdraw, whatever the individual key allows,
        # and WEEX exposes no endpoint for a single key's permissions. So a key is
        # accepted when it authenticates, the account can trade futures and the
        # futures balance can be read; Withdraw and Transfer being off on the key
        # is confirmed by the user (transfers_disabled, required by the connect
        # route). SM7X never calls a WEEX withdrawal or transfer endpoint.
        can_trade = permission(info, "canTrade")
        self.trading_balance(key, secret)
        return KeyInfo(can_trade, False, False, None)

    def ensure_margin_mode(self, key, secret):
        # WEEX applies margin mode separately for each symbol before opening.
        self.call("account/accountConfig", auth=(key, secret))

    def instruments(self):
        rows = self.call("market/exchangeInfo")["symbols"]
        return {r["symbol"]: dict(tick=10**-int(r["pricePrecision"]), qty_step=10**-int(r["quantityPrecision"]),
                min_qty=float(r["minOrderSize"]), max_market_qty=min(float(r["maxOrderSize"]),
                float(r.get("marketOpenLimitSize") or r["maxOrderSize"])), min_notional=0,
                max_leverage=float(r["maxLeverage"])) for r in rows if r["contractType"] == "PERPETUAL"
                and r["quoteAsset"] == r["marginAsset"] == "USDT" and r.get("underlyingType") == "COIN"}

    def tickers(self):
        return self.call("market/ticker/24hr")

    def quote_maps(self):
        spot = request_json(self.NAME, "https://api-spot.weex.com/api/v3/market/ticker/bookTicker")
        return quotes(spot), quotes(self.call("market/ticker/bookTicker"))

    def entry_quote(self, symbol, *, with_depth=False):
        if with_depth:
            return self.depth_quote(symbol)
        rows = self.call("market/ticker/bookTicker", {"symbol": symbol})
        row = rows[0] if isinstance(rows, list) and rows else rows
        if not isinstance(row, dict) or symbol not in quotes([row]):
            raise ExchangeError("WEEX order book is unavailable or stale.")
        return dict(bid=float(row["bidPrice"]), ask=float(row["askPrice"]), exchange_ms=int(row["time"]),
                    received_ms=time.time_ns()//1_000_000)

    def depth_quote(self, symbol):
        """Top of book plus 200 levels per side and a mark price, for the pre-entry exit depth check.
        WEEX depth carries no timestamp, so the local receive time stamps the snapshot."""
        mark = None
        try:
            rows = self.call("market/premiumIndex", {"symbol": symbol})
            row = rows[0] if isinstance(rows, list) and rows else rows
            value = float(row["markPrice"])
            if row["symbol"] == symbol and math.isfinite(value) and value > 0:
                mark = dict(price=value, observed_ms=time.time_ns()//1_000_000)
        except (ExchangeError, TypeError, KeyError, ValueError, IndexError, OverflowError):
            pass
        book = self.call("market/depth", {"symbol": symbol, "limit": 200})
        try:
            bid, ask = float(book["bids"][0][0]), float(book["asks"][0][0])
        except (KeyError, IndexError, ValueError, TypeError):
            raise ExchangeError("WEEX order book is unavailable.", 502) from None
        if not (0 < bid < ask and math.isfinite(ask)):
            raise ExchangeError("WEEX order book has invalid prices.", 502)
        received = time.time_ns()//1_000_000
        return dict(bid=bid, ask=ask, exchange_ms=received, received_ms=received,
                    depth=dict(bids=book["bids"], asks=book["asks"], mark=mark))

    def bars(self, symbol, interval, limit, end):
        aggregate = str(interval) == "3"
        params = dict(symbol=symbol, interval="1m" if aggregate else interval_name(interval),
                      limit=limit*3+2 if aggregate else limit)
        path = "market/klines"
        if end is not None:
            path = "market/historyKlines"
            # WEEX rejects endTime on its own (code -1128): it needs startTime with it.
            limit = min(params["limit"], 100)
            step = (1 if aggregate else int(interval)) * 60000
            params.update(startTime=end - (limit - 1) * step, endTime=end, limit=limit)
        bars = sorted(([int(r[0]), *map(float, r[1:6])] for r in self.call(path, params)), key=lambda r:r[0])
        if not aggregate:
            return bars
        indexed = {r[0]: r for r in bars}
        result = []
        for t, first in indexed.items():
            if t % 180000 or t+60000 not in indexed or t+120000 not in indexed:
                continue
            group = [first, indexed[t+60000], indexed[t+120000]]
            result.append([t, first[1], max(r[2] for r in group), min(r[3] for r in group),
                           group[-1][4], sum(r[5] for r in group)])
        return result

    def trading_balance(self, key, secret):
        rows = self.call("account/balance", auth=(key, secret))
        row = next((r for r in rows if r["asset"] == "USDT"), None)
        return (float(row["balance"])+float(row["unrealizePnl"]), float(row["availableBalance"])) if row else (0, 0)

    def open_positions(self, key, secret):
        result = []
        for r in self.call("account/position/allPosition", auth=(key, secret)):
            qty = float(r["size"])
            if qty <= 0 or r["asset"] != "USDT":
                continue
            long = r["side"] == "LONG"
            entry, pnl = float(r["openValue"])/qty, float(r["unrealizePnl"])
            result.append(dict(symbol=r["symbol"], side="Buy" if long else "Sell", size=qty, entry_price=entry,
                               mark_price=entry+(pnl if long else -pnl)/qty, unrealised_pnl=pnl, leverage=float(r["leverage"])))
        return result

    def taker_fee_rate(self, key, secret, symbol):
        r = self.call("account/commissionRate", {"symbol": symbol}, auth=(key, secret))
        return float(r.get("apiTakerCommissionRate") or r["takerCommissionRate"])

    def set_leverage(self, key, secret, symbol, leverage):
        auth = (key, secret)
        mode = "CROSSED" if settings.bot_margin_mode == "cross" else "ISOLATED"
        rows = self.call("account/symbolConfig", {"symbol": symbol}, auth=auth)
        row = next((r for r in rows if r["symbol"] == symbol), {})
        if row.get("marginType") != mode or row.get("separatedType") != "COMBINED":
            self.call("account/marginType", dict(symbol=symbol, marginType=mode, separatedType="COMBINED"), auth=auth, method="POST")
        lev = str(int(leverage))
        fields = dict(crossLeverage=lev) if mode == "CROSSED" else dict(isolatedLongLeverage=lev, isolatedShortLeverage=lev)
        self.call("account/leverage", dict(symbol=symbol, marginType=mode, **fields), auth=auth, method="POST")

    def order(self, key, secret, symbol, side, qty, link_id, *, price=None, tp=None, sl=None, closing=False):
        action = ("Sell" if side == "Buy" else "Buy") if closing else side
        p = dict(symbol=symbol, positionSide="LONG" if side == "Buy" else "SHORT", side=action.upper(),
                 type="LIMIT" if price else "MARKET", quantity=qty, newClientOrderId=link_id)
        if closing:
            p["reduceOnly"] = True
        else:
            source = "MARK_PRICE" if settings.bot_trigger_price == "MarkPrice" else "CONTRACT_PRICE"
            if tp:
                p.update(tpTriggerPrice=tp, TpWorkingType=source)
            p.update(slTriggerPrice=sl, SlWorkingType=source)
        if price:
            p.update(price=price, timeInForce="POST_ONLY")
        return accepted(self.NAME, self.call("order", p, auth=(key, secret), method="POST"))

    def order_state(self, key, secret, symbol, order_id):
        return order_state(self.call("order", {"orderId": order_id}, auth=(key, secret)))

    def cancel_order(self, key, secret, symbol, order_id):
        try:
            self.call("order", {"orderId": order_id}, auth=(key, secret), method="DELETE")
        except ExchangeError as error:
            # The pending-order manager reads the final filled quantity immediately after cancel.
            if error.code != "FAILED_ORDER_FILLED":
                raise

    def fills(self, key, secret, symbol, *, order_id=None, start=None, end=None):
        params = dict(symbol=symbol, limit=100)
        if order_id:
            params["orderId"] = order_id
        else:
            params.update(startTime=start, endTime=end)
        rows = self.call("userTrades", params, auth=(key, secret))
        if len(rows) >= 100:
            raise ExchangeError("WEEX execution window exceeds one page.")
        return [dict(id=str(r["id"]), order_id=str(r["orderId"]), time=int(r["time"]), side=r["side"].title(),
                     position_side=r["positionSide"], price=float(r["price"]), qty=float(r["qty"]), fee=float(r["commission"]),
                     fee_currency=r["commissionAsset"], is_maker=r["maker"], realized=float(r["realizedPnl"]))
                for r in rows if r["symbol"] == symbol and (not order_id or str(r["orderId"]) == str(order_id))]

    def funding(self, key, secret, symbol, start, end):
        r = self.call("account/income", dict(asset="USDT", symbol=symbol, incomeType="position_funding",
                      startTime=start, endTime=end), method="POST", auth=(key, secret))
        if r.get("hasNextPage"):
            raise ExchangeError("WEEX funding window exceeds one page.")
        return sum(float(i["income"]) for i in r["items"] if i["symbol"] == symbol and i["incomeType"] == "position_funding")
