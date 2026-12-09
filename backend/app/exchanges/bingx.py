"""BingX VST perpetual trading and public BingX spot references."""
import hashlib
import hmac
import json
import math
import re
import time
from dataclasses import replace
from datetime import datetime, timezone
from urllib.parse import urlencode

from app.config import settings
from app.exchanges.base import ExchangeError, KeyInfo
from app.exchanges.demo import DemoPerpetual, accepted, flag, permission, interval_name, order_state, quotes, request_json, safe_reason

PERMISSIONS_PATH = "v1/account/apiPermissions"
OPEN_ORDERS_PATH = "swap/v2/trade/openOrders"
OPEN_ORDERS_REUSE = 10  # seconds one account-wide open-orders list serves every coin's stop check
RATE_LIMIT_PAUSE = 60  # seconds to wait after a rate limit that names no unblock time


def contract(symbol):
    return symbol.removesuffix("USDT") + "-USDT"


def lot_step(row):
    """Quantity step: the coarser of quantityPrecision and the contract size. BingX demo lists INJ
    with 3 decimals but size 1, and fills only whole INJ."""
    return max(10**-int(row["quantityPrecision"]), float(row.get("size") or 0))


def account(key):
    return hashlib.sha256(key.encode()).digest()


def rate_limit_message(until):
    """Same text for the whole block, so each trade records one warning per block."""
    return (f"BingX rate limit: stop checks paused until {datetime.fromtimestamp(until, timezone.utc):%H:%M:%S} UTC "
            "(stops already on the exchange stay in place).")


class BingX(DemoPerpetual):
    NAME = "BingX"
    host = "https://open-api-vst.bingx.com"

    def __init__(self):
        self.order_retry = {}
        self.open_orders_cache = {}  # account -> (fetched_at, rows), one list for all coins
        self.open_orders_pause = {}  # account -> time BingX unblocks its open-orders endpoint

    def order_request(self, key, secret, pair, order_id, method="GET"):
        """Respect BingX cooldowns separately for order queries and cancellations."""
        now = time.time()
        scope = (hashlib.sha256(key.encode()).digest(), method)
        target = (*scope, pair, str(order_id))
        for token in (scope, target):
            if token in self.order_retry:
                until, code = self.order_retry[token]
                if now < until:
                    raise ExchangeError("BingX order lookup deferred.", 502, code)
                del self.order_retry[token]
        try:
            return self.call("swap/v2/trade/order", dict(symbol=pair, orderId=order_id),
                             auth=(key, secret), method=method)
        except ExchangeError as error:
            if error.code in (109421, 109429):
                match = re.search(r"retry after time:\s*(\d{13})", error.message, re.I)
                until = max(now + 1, int(match[1]) / 1000) if match else now + 480
                self.order_retry = {k: v for k, v in self.order_retry.items() if v[0] > now}
                self.order_retry[scope if error.code == 109429 else target] = (until, error.code)
            raise

    def lookup_order(self, key, secret, pair, order_id):
        try:
            data = self.order_request(key, secret, pair, order_id)
            return data.get("order", data)
        except ExchangeError as error:
            if error.code not in (109421, 109429):
                raise
        data = self.call("swap/v2/trade/allOrders", dict(symbol=pair, limit=100), auth=(key, secret))
        rows = data if isinstance(data, list) else data.get("orders") or []
        return next((r for r in rows if r.get("symbol") == pair and str(r.get("orderId")) == str(order_id)), None)

    def call(self, path, params=None, *, auth=None, method="GET", timeout=8):
        p = dict(params or {})
        headers = {"X-SOURCE-KEY": "BX-AI-SKILL"}
        if auth:
            key, secret = auth
            headers["X-BX-APIKEY"] = key
            p["timestamp"] = time.time_ns()//1_000_000
            p = dict(sorted(p.items()))
            raw = "&".join(f"{k}={v}" for k, v in p.items())
            p["signature"] = hmac.new(secret.encode(), raw.encode(), hashlib.sha256).hexdigest()
        url = self.host + "/openApi/" + path
        if p:
            url += "?" + urlencode(p)
        if auth and method != "GET":
            self.open_orders_cache.pop(account(auth[0]), None)  # the order list is about to change
        result = request_json(self.NAME, url, method, headers, timeout=timeout)
        if not isinstance(result, dict):
            raise ExchangeError("BingX returned an unexpected response.", 502)
        # This account endpoint returns the permission object directly on success.
        if path == PERMISSIONS_PATH and "code" not in result and isinstance(result.get("permissions"), list):
            return result
        code = str(result.get("code", ""))
        if not code.isascii() or not code.isdecimal() or len(code) > 10:
            raise ExchangeError("BingX returned an unrecognized response. Please retry.", 502)
        if code != "0":
            reason = safe_reason(result.get("msg"))
            detail = f": {reason}" if reason else ""
            raise ExchangeError(f"BingX rejected the request (code {code}){detail}.", code=int(code))
        if "data" not in result:
            raise ExchangeError("BingX returned an incomplete response.", 502)
        return result["data"]

    def check_key(self, key, secret):
        p = self.call(PERMISSIONS_PATH, auth=(key, secret))
        if isinstance(p, dict) and "permissions" in p:
            values = p["permissions"]
            if not isinstance(values, list) or any(str(v) not in {"1", "2", "3", "4", "5", "7"} for v in values):
                raise ExchangeError("BingX returned unrecognized API key permissions.", 502)
            grants = {int(v) for v in values}
            info = KeyInfo({2, 3} <= grants, 5 in grants, bool({4, 7} & grants), None)
        else:
            info = KeyInfo(permission(p, "enableFutures"), permission(p, "enableWithdrawals"),
                           permission(p, "enableInternalTransfer") or permission(p, "permitsUniversalTransfer"), None)
        if info.can_trade and not info.can_withdraw and not info.can_transfer:
            self.trading_balance(key, secret)
            info = replace(info, account_uid=self.account_uid(key, secret))
        return info

    def account_uid(self, key, secret):
        """The BingX account (uid) the key belongs to; None if BingX does not answer."""
        try:
            data = self.call("account/v1/uid", auth=(key, secret))
        except ExchangeError:
            return None
        uid = str(data.get("uid") or "").strip() if isinstance(data, dict) else ""
        return uid if uid and uid != "0" else None

    def hedge(self, key, secret):
        r = self.call("swap/v1/positionSide/dual", auth=(key, secret))
        return permission(r, "dualSidePosition")

    def ensure_margin_mode(self, key, secret):
        self.hedge(key, secret)  # margin mode is selected per contract during entry

    def instruments(self):
        rows = self.call("swap/v2/quote/contracts")
        return {r["symbol"].replace("-", ""): dict(tick=10**-int(r["pricePrecision"]),
                qty_step=lot_step(r), min_qty=float(r["tradeMinQuantity"]),
                max_market_qty=float(r.get("maxMarketQty") or "inf"), min_notional=float(r["tradeMinUSDT"]))
                for r in rows if r["symbol"].endswith("-USDT") and str(r["status"]) == "1"
                and flag(r["apiStateOpen"]) and flag(r["apiStateClose"])}

    def leverage_limit(self, key, secret, symbol, side):
        r = self.call("swap/v2/trade/leverage", dict(symbol=contract(symbol)), auth=(key, secret))
        return int(r["maxLongLeverage" if side == "Buy" else "maxShortLeverage"])

    def entry_capacity(self, key, secret, symbol, side, leverage):
        # Query after setting leverage: these limits apply to the current account,
        # side and leverage, including capacity already used by other orders.
        row = self.call("swap/v2/trade/leverage", dict(symbol=contract(symbol)), auth=(key, secret))
        direction = "Long" if side == "Buy" else "Short"
        try:
            actual = float(row[direction.lower() + "Leverage"])
            values = [float(row[field]) for field in
                      (f"available{direction}Vol", f"available{direction}Val", f"maxPosition{direction}Val")]
        except (TypeError, KeyError, ValueError):
            raise ExchangeError("BingX position limits unavailable.", 502) from None
        if actual != leverage or not all(math.isfinite(x) and x >= 0 for x in values):
            raise ExchangeError("BingX has not confirmed limits for the selected leverage.", 502)
        return values[0], min(values[1:])

    def tickers(self):
        return self.call("swap/v2/quote/ticker")

    def quote_maps(self):
        spot = request_json(self.NAME, "https://open-api.bingx.com/openApi/spot/v1/ticker/bookTicker",
                            headers={"X-SOURCE-KEY":"BX-AI-SKILL"})
        if str(spot.get("code")) != "0":
            raise ExchangeError("BingX spot quotes are unavailable.")
        return quotes(spot["data"], require_timestamp=True), quotes(self.tickers())

    def entry_quote(self, symbol, *, with_depth=False):
        mark = None
        if with_depth:
            # The worker detects a retracement on mark price. Sample it before
            # the entry quote so the baseline maker price is still fresh.
            try:
                mark_row = self.call("swap/v2/quote/premiumIndex", dict(symbol=contract(symbol)), timeout=1)
                if mark_row["symbol"] == contract(symbol):
                    value = float(mark_row["markPrice"])
                    if math.isfinite(value) and value > 0:
                        mark = dict(price=value, observed_ms=time.time_ns()//1_000_000)
            except (ExchangeError, TypeError, KeyError, ValueError, OverflowError):
                pass
        book = self.call("swap/v2/quote/depth", dict(symbol=contract(symbol), limit=100 if with_depth else 5),
                         timeout=2 if with_depth else 8)
        try:
            bid, ask = float(book["bids"][0][0]), float(book["asks"][0][0])
            stamp = int(book["T"])
        except (KeyError, IndexError, ValueError, TypeError):
            raise ExchangeError("BingX order book is unavailable.", 502) from None
        if not (0 < bid < ask and math.isfinite(ask)):
            raise ExchangeError("BingX order book has invalid prices.", 502)
        quote = dict(bid=bid, ask=ask, exchange_ms=stamp, received_ms=time.time_ns()//1_000_000)
        if with_depth:
            quote["depth"] = dict(bids=book.get("bidsCoin"), asks=book.get("asksCoin"), mark=mark)
        return quote

    def bars(self, symbol, interval, limit, end):
        params = dict(symbol=contract(symbol), interval=interval_name(interval), limit=limit)
        if end is not None:
            params["endTime"] = end
        rows = self.call("swap/v3/quote/klines", params)
        return sorted(([int(r["time"]), *[float(r[k]) for k in ("open","high","low","close","volume")]]
                       for r in rows), key=lambda r:r[0])

    def trading_balance(self, key, secret):
        rows = self.call("swap/v3/user/balance", auth=(key, secret))
        row = next((r for asset in ("VST","USDT") for r in rows if r["asset"] == asset), None)
        return (float(row["equity"]), float(row["availableMargin"])) if row else (0, 0)

    def open_positions(self, key, secret):
        result = []
        for r in self.call("swap/v2/user/positions", auth=(key, secret)):
            qty = abs(float(r["positionAmt"]))
            if qty == 0 or not r["symbol"].endswith("-USDT"):
                continue
            long = r["positionSide"] == "LONG" or (r["positionSide"] == "BOTH" and float(r["positionAmt"]) > 0)
            entry, pnl = float(r["avgPrice"]), float(r["unrealizedProfit"])
            result.append(dict(symbol=r["symbol"].replace("-", ""), side="Buy" if long else "Sell", size=qty,
                               entry_price=entry, mark_price=float(r.get("markPrice") or entry+(pnl if long else -pnl)/qty),
                               unrealised_pnl=pnl, leverage=float(r["leverage"]),
                               isolated=r.get("isolated") in (True, "true")))
        return result

    def taker_fee_rate(self, key, secret, symbol):
        r = self.call("swap/v2/user/commissionRate", auth=(key, secret))
        return float(r["commission"]["takerCommissionRate"])

    def prepare_leverage(self, key, secret, symbol, leverage, side):
        auth = (key, secret)
        p = dict(symbol=contract(symbol))
        mode = "CROSSED" if settings.bot_margin_mode == "cross" else "ISOLATED"
        if self.call("swap/v2/trade/marginType", p, auth=auth)["marginType"] != mode:
            self.call("swap/v2/trade/marginType", dict(p, marginType=mode), auth=auth, method="POST")
            # DOGE (6 Dec) opened isolated while the bot asked for cross and was liquidated before its
            # stop. Read the mode back after a switch; no entry unless BingX now reports it.
            now = self.call("swap/v2/trade/marginType", p, auth=auth)["marginType"]
            if now != mode:
                raise ExchangeError(f"BingX kept {contract(symbol)} on {now} margin instead of {mode}, so no entry.")
        direction = ("LONG" if side == "Buy" else "SHORT") if self.hedge(key, secret) else "BOTH"
        self.call("swap/v2/trade/leverage", dict(p, side=direction, leverage=int(leverage)), auth=auth, method="POST")

    def order(self, key, secret, symbol, side, qty, link_id, *, price=None, tp=None, sl=None, closing=False):
        hedge = self.hedge(key, secret)
        direction = ("LONG" if side == "Buy" else "SHORT") if hedge else "BOTH"
        action = ("Sell" if side == "Buy" else "Buy") if closing else side
        p = dict(symbol=contract(symbol), side=action.upper(), positionSide=direction,
                 type="LIMIT" if price else "MARKET", quantity=qty, clientOrderId=link_id)
        if price:
            p.update(price=price, timeInForce="PostOnly")
        if closing:
            if not hedge:
                p["reduceOnly"] = "true"
        else:
            source = "MARK_PRICE" if settings.bot_trigger_price == "MarkPrice" else "CONTRACT_PRICE"
            for field, kind, level in (("takeProfit","TAKE_PROFIT_MARKET",tp), ("stopLoss","STOP_MARKET",sl)):
                if not level:
                    continue  # e.g. the trend strategy enters with a stop loss only
                p[field] = json.dumps(dict(type=kind, stopPrice=float(level), workingType=source), separators=(",",":"))
        r = self.call("swap/v2/trade/order", p, auth=(key, secret), method="POST")
        return accepted(self.NAME, r.get("order", r))

    def open_orders(self, key, secret, symbol):
        """This coin's open orders, taken from one list of the whole account.

        BingX blocks its open-orders endpoint for 5 minutes when it is asked too often, and asking once
        per coin every check tripped it. One list now serves every coin for a few seconds, and while
        BingX has the endpoint blocked nothing is sent until the time it gives."""
        scope, now = account(key), time.time()
        until = self.open_orders_pause.get(scope, 0)
        if now < until:
            raise ExchangeError(rate_limit_message(until), 502, 100410)
        fetched_at, rows = self.open_orders_cache.get(scope, (0, None))
        if rows is None or now - fetched_at >= OPEN_ORDERS_REUSE:
            try:
                data = self.call(OPEN_ORDERS_PATH, {}, auth=(key, secret))
            except ExchangeError as error:
                if error.code == 100410:
                    match = re.search(r"unblocked after\s*(\d{13})", error.message)
                    until = max(now + 1, int(match[1]) / 1000) if match else now + RATE_LIMIT_PAUSE
                    self.open_orders_pause[scope] = until
                    raise ExchangeError(rate_limit_message(until), 502, 100410) from None
                raise
            if not isinstance(data, dict) or not isinstance(data.get("orders"), list):
                raise ExchangeError("BingX could not confirm open orders.", 502)
            rows = data["orders"]
            self.open_orders_cache[scope] = (now, rows)
        return [r for r in rows if r.get("symbol") == contract(symbol)]

    @staticmethod
    def matching_stop(rows, symbol, side, stop, qty, source):
        closing = "SELL" if side == "Buy" else "BUY"
        leg = "LONG" if side == "Buy" else "SHORT"
        for r in rows:
            position_side = r.get("positionSide")
            if (r.get("symbol") != contract(symbol) or r.get("side") != closing
                    or r.get("type") != "STOP_MARKET" or r.get("workingType") != source
                    or r.get("status") not in ("NEW", "PENDING", "PARTIALLY_FILLED")
                    or not r.get("orderId") or float(r.get("stopPrice") or 0) != stop):
                continue
            whole = flag(r.get("closePosition"))
            if position_side != leg and not (position_side == "BOTH" and (whole or flag(r.get("reduceOnly")))):
                continue
            remaining = float(r.get("origQty") or r.get("quantity") or 0) - float(r.get("executedQty") or 0)
            if whole or remaining >= qty * (1 - 1e-10):
                return str(r["orderId"])
        return None

    def stop_reference(self, symbol, source):
        path, field = ("premiumIndex", "markPrice") if source == "MARK_PRICE" else ("price", "price")
        row = self.call("swap/v2/quote/" + path, {"symbol": contract(symbol)})
        price = float(row.get(field) or 0)
        if row.get("symbol") != contract(symbol) or not math.isfinite(price) or price <= 0:
            raise ExchangeError("BingX stop reference price unavailable.", 502)
        return price

    def place_stop(self, key, secret, symbol, side, qty, stop, source):
        hedge = self.hedge(key, secret)
        params = dict(symbol=contract(symbol), side="SELL" if side == "Buy" else "BUY",
                      positionSide=("LONG" if side == "Buy" else "SHORT") if hedge else "BOTH",
                      type="STOP_MARKET", quantity=qty, stopPrice=stop, workingType=source)
        if not hedge:
            params["reduceOnly"] = "true"
        data = self.call("swap/v2/trade/order", params, auth=(key, secret), method="POST")
        return accepted(self.NAME, data.get("order", data))

    def order_state(self, key, secret, symbol, order_id):
        row = self.lookup_order(key, secret, contract(symbol), order_id)
        return order_state(row) if row is not None else None

    def order_row(self, key, secret, symbol, order_id):
        """The raw order as BingX reports it, or None when BingX cannot find it."""
        return self.lookup_order(key, secret, contract(symbol), order_id)

    def cancel_order(self, key, secret, symbol, order_id):
        self.order_request(key, secret, contract(symbol), order_id, "DELETE")

    def fills(self, key, secret, symbol, *, order_id=None, start=None, end=None):
        auth = (key, secret)
        pair = contract(symbol)
        orders = {}

        def details(oid):
            if oid not in orders:
                row = self.lookup_order(key, secret, pair, oid)
                if row is None:
                    raise ExchangeError("BingX execution order details are pending.", 502)
                orders[oid] = row
            return orders[oid]

        try:
            if order_id:
                order = details(str(order_id))
                start = int(order["time"]) - 1000
                end = int(order["updateTime"]) + 1000
            params = dict(symbol=pair, startTs=start, endTs=end, pageSize=200)
            if order_id:
                params["orderId"] = order_id
            fills = {}
            for page in range(1, 21):
                data = self.call("swap/v2/trade/fillHistory", dict(params, pageIndex=page), auth=auth)
                rows = data if isinstance(data, list) else (data["fill_history_orders"] if "fill_history_orders" in data else data["fill_orders"])
                before = len(fills)
                for index, row in enumerate(rows):
                    oid = str(row["orderId"])
                    if row.get("symbol", pair) != pair or (order_id and oid != str(order_id)):
                        continue
                    fill_id = row.get("tradeId") or row.get("fillId") or row.get("id")
                    if fill_id is None:
                        if page != 1 or len(rows) >= params["pageSize"]:
                            raise ExchangeError("BingX did not identify its paginated fills.", 502)
                        fill_id = f"{oid}/{index}"
                    fill_id = str(fill_id)
                    side = str(row.get("side") or details(oid)["side"]).upper()
                    if side not in ("BUY", "SELL", "BID", "ASK"):
                        raise ValueError("Unknown side")
                    stamp = str(row.get("time") or row.get("filledTm") or row.get("tradeTime") or row["filledTime"])
                    if stamp.isdigit():
                        millis = int(stamp)
                    else:
                        dt = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                        if dt.tzinfo is None:
                            raise ValueError("Missing timezone")
                        millis = int(dt.timestamp() * 1000)
                    fill = dict(id=fill_id, order_id=oid, time=millis,
                                position_side=row.get("positionSide") or details(oid)["positionSide"],
                                side="Buy" if side in ("BUY", "BID") else "Sell",
                                qty=float(row.get("qty") or row["volume"]), price=float(row.get("price") or row["tradePrice"]),
                                fee=-float(row["fee"]) if "fee" in row else -float(row["commission"]),
                                fee_currency=row.get("commissionAsset") or row.get("currency") or "USDT",
                                is_maker=flag(row["maker"]) if "maker" in row else None,
                                realized=float(realized) if (realized := row.get("realizedPnl", row.get("realisedPNL"))) is not None else None)
                    fills[(oid, fill_id)] = fill
                if len(rows) < params["pageSize"]:
                    return list(fills.values())
                if len(fills) == before:
                    break
        except (TypeError, ValueError, KeyError, AttributeError):
            raise ExchangeError("BingX returned incomplete execution details.", 502) from None
        raise ExchangeError("BingX execution history could not be fully retrieved.", 502)

    def funding(self, key, secret, symbol, start, end):
        rows = self.call("swap/v2/user/income", dict(symbol=contract(symbol), incomeType="FUNDING_FEE",
                         startTime=start, endTime=end, limit=100), auth=(key, secret))
        if rows is None:
            # VST returns null for an empty filtered query. Confirm coverage using
            # the account ledger before treating that response as zero funding.
            ledger = self.call("swap/v2/user/income", dict(limit=100), auth=(key, secret))
            if not isinstance(ledger, list) or (len(ledger) >= 100 and min(int(r["time"]) for r in ledger) >= start):
                raise ExchangeError("BingX funding history is incomplete.", 502)
            rows = [r for r in ledger if start <= int(r["time"]) <= end]
        if len(rows) >= 100:
            raise ExchangeError("BingX funding window exceeds one page.")
        return sum(float(r["income"]) for r in rows if r["incomeType"] == "FUNDING_FEE" and r["symbol"] == contract(symbol))
