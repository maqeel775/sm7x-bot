"""Bybit V5 API client.

Signing, from Bybit's integration guide: HMAC-SHA256, keyed with the API secret,
over  timestamp + api_key + recv_window + (query string or JSON body),  sent as
hex in X-BAPI-SIGN.
"""

import hashlib
import hmac
import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal

from app.config import settings
from app.exchanges.base import ExchangeError, KeyInfo

NAME = "Bybit"
RECV_WINDOW = "5000"  # milliseconds a signed request stays valid
TIMEOUT_SECONDS = 10

# Bybit retCode values that mean something specific about the key.
_KEY_ERRORS = {
    10003: "Bybit does not recognise this API key. Check that it is copied in full.",
    10004: "The API secret does not match this API key. Copy the secret again.",
    10005: "Bybit says this key has no permission. Turn on Read-Write with trading on the key.",
    10010: "This key is locked to other IP addresses. Add this server's IP to the key on Bybit, or create a key without an IP restriction.",
    33004: "This API key has expired. Create a new one on Bybit.",
}
_CLOCK_ERROR = 10002


def _site() -> str:
    """Which Bybit site BYBIT_BASE_URL points at, in words."""
    url = settings.bybit_base_url
    if "testnet" in url:
        return "testnet"
    if "demo" in url:
        return "demo trading"
    return "main site"


def allows_transfer_keys() -> bool:
    """Keys with Transfer permission are accepted on testnet only.

    On testnet the Funding balance (which needs a Wallet permission) is useful and
    the money is not real. On the main site a bot key must never move funds.
    Withdrawal is refused everywhere.
    """
    return _site() == "testnet"


def _unknown_key() -> ExchangeError:
    # Keys from one Bybit site are unknown to the others, so say which one was asked.
    return ExchangeError(
        f"Bybit ({_site()}) does not recognise this API key. Check that it is copied in full "
        f"and was created on the Bybit {_site()}."
    )


def sign(api_secret: str, timestamp: str, api_key: str, payload: str) -> str:
    message = timestamp + api_key + RECV_WINDOW + payload
    return hmac.new(api_secret.encode(), message.encode(), hashlib.sha256).hexdigest()


def _get(path: str, api_key: str, api_secret: str, params: dict | None = None) -> dict:
    """A signed GET. Returns the "result" part of Bybit's answer or raises ExchangeError."""
    return _request("GET", path, api_key, api_secret, params=params)


def _post(path: str, api_key: str, api_secret: str, body: dict) -> dict:
    """A signed POST with a JSON body (orders, leverage, margin mode)."""
    if path == "/v5/order/create" and body.get("category") != "linear":
        raise ExchangeError("SM7X only submits linear perpetual orders.")
    return _request("POST", path, api_key, api_secret, body=body)


def _request(method: str, path: str, api_key: str, api_secret: str, params: dict | None = None, body: dict | None = None) -> dict:
    query = urllib.parse.urlencode(params or {})
    payload = json.dumps(body, separators=(",", ":")) if body is not None else query
    timestamp = str(int(time.time() * 1000))
    url = settings.bybit_base_url.rstrip("/") + path + (f"?{query}" if query and method == "GET" else "")
    headers = {
        "X-BAPI-API-KEY": api_key,
        "X-BAPI-TIMESTAMP": timestamp,
        "X-BAPI-RECV-WINDOW": RECV_WINDOW,
        "X-BAPI-SIGN": sign(api_secret, timestamp, api_key, payload),
        "Accept": "application/json",
        "User-Agent": "SM7X/0.1",
    }
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = payload.encode()
    return _send(urllib.request.Request(url, data=data, method=method, headers=headers))


def _public(path: str, params: dict | None = None, *, timeout=TIMEOUT_SECONDS) -> dict:
    """An unsigned GET for public market data (prices, candles, instruments)."""
    query = urllib.parse.urlencode(params or {})
    url = settings.bybit_base_url.rstrip("/") + path + (f"?{query}" if query else "")
    return _send(urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "SM7X/0.1"}), timeout=timeout)


def _send(request: urllib.request.Request, *, timeout=TIMEOUT_SECONDS) -> dict:
    http_status = 200
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as error:
        http_status = error.code
        raw = error.read()
    except (urllib.error.URLError, TimeoutError, OSError):
        raise ExchangeError("Could not reach Bybit. Check the internet connection and try again.", 502) from None

    try:
        data = json.loads(raw)
        code = int(data["retCode"])
    except (ValueError, KeyError, TypeError):
        # No readable answer. Bybit does this for unknown keys (401) and blocked regions (403).
        if http_status == 401:
            raise _unknown_key() from None
        if http_status == 403:
            raise ExchangeError(
                "Bybit refused the connection (403). It blocks some countries and rate-limits busy IP addresses.", 502
            ) from None
        raise ExchangeError(f"Bybit gave an unexpected answer (HTTP {http_status}). Try again shortly.", 502) from None

    if code == 0:
        result = data.get("result")
        return result if isinstance(result, dict) else {}
    if code == 10003:
        raise _unknown_key()
    if code in _KEY_ERRORS:
        raise ExchangeError(_KEY_ERRORS[code], code=code)
    if code == _CLOCK_ERROR:
        raise ExchangeError("Bybit rejected the request time. Set this server's clock to update automatically.", 502, code)
    message = str(data.get("retMsg") or "unknown error")[:200]
    raise ExchangeError(f"Bybit returned an error: {message} (code {code}).", code=code)


def _parse_time(value) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    # Bybit sends a year-1970 or far-future date for keys that do not expire.
    if parsed.year < 2000 or parsed.year > 2100:
        return None
    return parsed


def check_key(api_key: str, api_secret: str) -> KeyInfo:
    """Ask Bybit about the key (GET /v5/user/query-api). Proves key and secret are valid."""
    return _key_info(_get("/v5/user/query-api", api_key, api_secret))


def key_warnings(key: KeyInfo) -> list[str]:
    """Problems with a key that is already connected, for example after its
    permissions were changed on Bybit. The same rules as when connecting."""
    warnings = []
    if key.can_withdraw:
        warnings.append("This key can now withdraw funds. Turn Withdrawal off for this key on Bybit, or disconnect it.")
    if key.can_transfer and not allows_transfer_keys():
        warnings.append(
            "This key can now transfer funds between your Bybit accounts. "
            "Turn Transfers off for this key on Bybit, or disconnect it."
        )
    if not key.can_trade:
        warnings.append("This key is now read-only, so the bot cannot trade with it. Turn on Read-Write on Bybit.")
    return warnings


def _key_info(info: dict) -> KeyInfo:
    permissions = info.get("permissions")
    if not isinstance(permissions, dict):
        permissions = {}

    def granted(group: str) -> list:
        value = permissions.get(group)
        return value if isinstance(value, list) else []

    wallet = granted("Wallet")
    read_only = info.get("readOnly") not in (0, "0")
    trading = granted("ContractTrade") or granted("Spot") or granted("Derivatives")

    return KeyInfo(
        can_trade=bool(trading) and not read_only,
        can_withdraw="Withdraw" in wallet,
        can_transfer="AccountTransfer" in wallet or "SubMemberTransfer" in wallet,
        expires_at=_parse_time(info.get("expiredAt")),
        account_uid=_uid(info.get("userID")),
    )


def _uid(value) -> str | None:
    text = str(value or "").strip()
    return text if text and text != "0" else None


def account_uid(api_key: str, api_secret: str) -> str | None:
    """The Bybit account (userID) the key belongs to."""
    return _key_info(_get("/v5/user/query-api", api_key, api_secret)).account_uid


# ---------------------------------------------------------------- account summary

MAX_PAGES = 5  # pages of history to read per list (up to 500 rows)


def _number(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _pages(path: str, api_key: str, api_secret: str, params: dict) -> list:
    """Every row of a paged Bybit list, following nextPageCursor."""
    rows, cursor = [], ""
    for _ in range(MAX_PAGES):
        page_params = dict(params, cursor=cursor) if cursor else params
        result = _get(path, api_key, api_secret, page_params)
        batch = result.get("list")
        rows.extend(batch if isinstance(batch, list) else [])
        cursor = result.get("nextPageCursor") or ""
        if not cursor:
            break
    return rows


def _account(api_key, api_secret):
    info = _get("/v5/user/query-api", api_key, api_secret)
    uid = info.get("userID")
    return {
        "warnings": key_warnings(_key_info(info)),
        "uid": str(uid) if uid not in (None, "", 0) else None,
        "key_name": str(info.get("note") or "") or None,
        "account_type": "Main account" if info.get("isMaster", True) else "Subaccount",
        "network": _site(),
    }


def _balance(api_key, api_secret):
    result = _get("/v5/account/wallet-balance", api_key, api_secret, {"accountType": "UNIFIED"})
    rows = result.get("list") or [{}]
    wallet = rows[0] if isinstance(rows[0], dict) else {}
    coins = []
    for coin in wallet.get("coin") or []:
        usd = _number(coin.get("usdValue"))
        if usd >= 0.01:
            coins.append({"coin": coin.get("coin"), "amount": _number(coin.get("walletBalance")), "usd_value": round(usd, 2)})
    coins.sort(key=lambda item: item["usd_value"], reverse=True)
    return {
        "currency": "USD",
        "total_equity": round(_number(wallet.get("totalEquity")), 2),
        "wallet_balance": round(_number(wallet.get("totalWalletBalance")), 2),
        "available": round(_available(wallet), 2),
        "unrealised_pnl": round(_number(wallet.get("totalPerpUPL")), 2),
        "coins": coins[:6],
    }


STABLECOINS = {"USDT", "USDC", "USD"}


def _spot_prices() -> dict:
    """Last price in USDT for every spot pair quoted in USDT (public, no key needed)."""
    rows = _public("/v5/market/tickers", {"category": "spot"}).get("list") or []
    return {row["symbol"][:-4]: _number(row.get("lastPrice")) for row in rows if str(row.get("symbol", "")).endswith("USDT")}


def _funding_balance(api_key, api_secret):
    """The Funding account, valued in USD with Bybit's spot prices."""
    result = _get("/v5/asset/transfer/query-account-coins-balance", api_key, api_secret, {"accountType": "FUND"})
    held = [row for row in result.get("balance") or [] if _number(row.get("walletBalance")) > 0]
    prices = _spot_prices() if any(row.get("coin") not in STABLECOINS for row in held) else {}
    coins, total, available = [], 0.0, 0.0
    for row in held:
        coin = row.get("coin")
        price = 1.0 if coin in STABLECOINS else prices.get(coin, 0.0)
        amount = _number(row.get("walletBalance"))
        total += amount * price
        available += _number(row.get("transferBalance")) * price
        if amount * price >= 0.01:
            coins.append({"coin": coin, "amount": amount, "usd_value": round(amount * price, 2)})
    coins.sort(key=lambda item: item["usd_value"], reverse=True)
    return {"total_equity": round(total, 2), "wallet_balance": round(total, 2), "available": round(available, 2), "coins": coins[:6]}


def _positions(api_key, api_secret):
    rows = _pages("/v5/position/list", api_key, api_secret, {"category": "linear", "settleCoin": "USDT", "limit": 200})
    positions = []
    for row in rows:
        if _number(row.get("size")) <= 0:
            continue
        positions.append(
            {
                "symbol": row.get("symbol"),
                "side": row.get("side"),
                "size": _number(row.get("size")),
                "entry_price": _number(row.get("avgPrice")),
                "mark_price": _number(row.get("markPrice")),
                "take_profit": _number(row.get("takeProfit")),
                "leverage": row.get("leverage"),
                "unrealised_pnl": round(_number(row.get("unrealisedPnl")), 2),
            }
        )
    return positions


def _profit_since(api_key, api_secret, start_ms):
    rows = _pages("/v5/position/closed-pnl", api_key, api_secret, {"category": "linear", "startTime": start_ms, "limit": 100})
    return round(sum(_number(row.get("closedPnl")) for row in rows), 2)


def _trades_since(api_key, api_secret, start_ms):
    """Orders filled since start_ms, futures and spot. An order filled in parts counts once."""
    orders = set()
    for category in ("linear", "spot"):
        rows = _pages("/v5/execution/list", api_key, api_secret, {"category": category, "startTime": start_ms, "limit": 100})
        orders.update(
            (category, row.get("orderId") or row.get("execId"))
            for row in rows
            if row.get("execType", "Trade") == "Trade"
        )
    return len(orders)


def account_summary(api_key: str, api_secret: str, day_start_ms: int, history: bool = True) -> dict:
    """Who the key belongs to, balance, open positions, and today's profit and trades.

    The account and balance are required. Positions, profit and trades are filled
    when Bybit answers and left as None (with a note) when it does not.
    """
    jobs = {
        "account": (_account, ()),
        "balance": (_balance, ()),
        "positions": (_positions, ()),
    }
    if history:  # today's profit and trades for the whole account, read from Bybit
        jobs["profit_today"] = (_profit_since, (day_start_ms,))
        jobs["trades_today"] = (_trades_since, (day_start_ms,))
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = {name: pool.submit(fn, api_key, api_secret, *args) for name, (fn, args) in jobs.items()}
        summary, notes = {}, []
        for name, future in futures.items():
            try:
                summary[name] = future.result()
            except ExchangeError as error:
                if name in ("account", "balance"):
                    raise
                summary[name] = None
                notes.append(error.message)
    # Which balance to show: Unified Trading (live) or Funding (local/testing).
    # Unrealised profit always comes from Unified Trading, where positions live.
    summary["balance"]["account"] = "Unified Trading"
    if not settings.show_unified_trading_balance:
        try:
            summary["balance"].update(_funding_balance(api_key, api_secret), account="Funding")
        except ExchangeError as error:
            if error.message == _KEY_ERRORS[10005]:
                # Bybit hides the Funding balance from keys without a Wallet permission.
                notes.append(
                    "Bybit only shows the Funding balance to keys with a Wallet permission, "
                    "which SM7X does not allow, so this is the Unified Trading balance."
                )
            else:
                notes.append(f"Funding balance unavailable, so this is the Unified Trading balance. {error.message}")
    summary["warnings"] = summary["account"].pop("warnings", [])
    summary["notes"] = sorted(set(notes))
    summary["exchange_name"] = NAME
    summary["updated_at"] = datetime.now(timezone.utc).isoformat()
    return summary


# ---------------------------------------------------------------- trading (used by the bot)

def _decimals(step: float) -> int:
    exponent = Decimal(str(step)).normalize().as_tuple().exponent
    return max(0, -exponent)


def floor_to_step(value: float, step: float) -> float:
    """Round down to a multiple of step (order quantities)."""
    d = Decimal(str(step))
    return float((Decimal(str(value)) / d).to_integral_value(ROUND_FLOOR) * d)


def ceil_to_step(value: float, step: float) -> float:
    """Round up to a multiple of step."""
    d = Decimal(str(step))
    return float((Decimal(str(value)) / d).to_integral_value(ROUND_CEILING) * d)


def away_from(entry: float, target: float, step: float) -> float:
    """Round target to the price step, away from entry, and at least one step from it."""
    if target >= entry:
        first_above = floor_to_step(entry, step) + step  # smallest step price strictly above entry
        return max(ceil_to_step(target, step), first_above)
    first_below = ceil_to_step(entry, step) - step  # largest step price strictly below entry
    return min(floor_to_step(target, step), first_below)


def round_to_step(value: float, step: float) -> float:
    """Round to the nearest multiple of step (prices)."""
    d = Decimal(str(step))
    return float((Decimal(str(value)) / d).to_integral_value(ROUND_HALF_UP) * d)


def format_step(value: float, step: float) -> str:
    """The number as Bybit wants it: no more decimals than the step has."""
    return f"{value:.{_decimals(step)}f}"


# Bybit marks contracts on stocks, metals and the like with a symbolType (e.g. "stock",
# "commodity"); crypto contracts have none. The bot trades crypto only.
NON_CRYPTO_TYPES = {"stock", "commodity", "forex", "fx", "index", "etf", "equity", "metal"}


def is_crypto(row: dict) -> bool:
    return str(row.get("symbolType") or "").lower() not in NON_CRYPTO_TYPES and not row.get("underlyingTicker")


def instruments() -> dict:
    """Trading rules for every live crypto USDT perpetual: price tick, quantity step, minimums, max leverage."""
    rules, cursor = {}, ""
    for _ in range(5):
        params = {"category": "linear", "limit": 1000}
        if cursor:
            params["cursor"] = cursor
        result = _public("/v5/market/instruments-info", params)
        for row in result.get("list") or []:
            if row.get("status") != "Trading" or row.get("contractType") != "LinearPerpetual" or row.get("quoteCoin") != "USDT":
                continue
            if not is_crypto(row):
                continue
            lot, price, lev = row.get("lotSizeFilter") or {}, row.get("priceFilter") or {}, row.get("leverageFilter") or {}
            rules[row["symbol"]] = {
                "tick": _number(price.get("tickSize")) or 0.0001,
                "qty_step": _number(lot.get("qtyStep")) or 1.0,
                "min_qty": _number(lot.get("minOrderQty")),
                "max_market_qty": _number(lot.get("maxMktOrderQty")) or float("inf"),
                "min_notional": _number(lot.get("minNotionalValue")) or 5.0,
                "max_leverage": _number(lev.get("maxLeverage")) or 1.0,
            }
        cursor = result.get("nextPageCursor") or ""
        if not cursor:
            break
    return rules


def top_symbols(count: int, allowed: dict) -> list[dict]:
    """The count most traded USDT perpetuals by 24h turnover, from the allowed set."""
    result = _public("/v5/market/tickers", {"category": "linear"})
    rows = [
        {"symbol": row["symbol"], "turnover": _number(row.get("turnover24h")), "price": _number(row.get("lastPrice"))}
        for row in result.get("list") or []
        if row.get("symbol") in allowed
    ]
    rows.sort(key=lambda row: row["turnover"], reverse=True)
    return rows[:count]


def quote_maps():
    """Public quotes on the configured exchange. Spot is read-only."""
    def fetch(category):
        rows = _public("/v5/market/tickers", {"category": category})["list"]
        return {r["symbol"]: (_number(r.get("bid1Price")), _number(r.get("ask1Price")))
                for r in rows if 0 < _number(r.get("bid1Price")) <= _number(r.get("ask1Price"))}
    with ThreadPoolExecutor(max_workers=2) as pool:
        return tuple(pool.map(fetch, ("spot", "linear")))


def candles(symbol: str, interval: str, limit: int, now_ms: int | None = None) -> list[list[float]]:
    """Closed candles, oldest first: [start, open, high, low, close, volume]. The forming one is dropped."""
    result = _public("/v5/market/kline", {"category": "linear", "symbol": symbol, "interval": interval, "limit": limit})
    length_ms = int(interval) * 60_000
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    rows = []
    for row in reversed(result.get("list") or []):
        start = int(row[0])
        if start + length_ms > now_ms:
            continue  # still forming
        rows.append([start] + [_number(value) for value in row[1:6]])
    return rows


def _available(wallet: dict) -> float:
    """Money free to open new positions, in USD.

    Bybit's account-wide totalAvailableBalance is worked out for cross margin; in
    isolated margin it reads 0. Then the free USDT is the wallet balance minus what
    open positions, open orders and spot orders already hold.
    """
    account = _number(wallet.get("totalAvailableBalance"))
    if account > 0:
        return account
    for coin in wallet.get("coin") or []:
        if coin.get("coin") == "USDT":
            held = sum(_number(coin.get(field)) for field in ("totalPositionIM", "totalOrderIM", "locked"))
            return max(0.0, _number(coin.get("walletBalance")) - held)
    return 0.0


def trading_balance(api_key: str, api_secret: str) -> tuple[float, float]:
    """(equity, available) of the Unified Trading account, in USD."""
    result = _get("/v5/account/wallet-balance", api_key, api_secret, {"accountType": "UNIFIED"})
    rows = result.get("list") or [{}]
    wallet = rows[0] if isinstance(rows[0], dict) else {}
    available = (_number(wallet.get("totalAvailableBalance")) if settings.bot_margin_mode == "cross"
                 else _available(wallet))
    return _number(wallet.get("totalEquity")), max(0.0, available)


def margin_mode(api_key: str, api_secret: str) -> str:
    """REGULAR_MARGIN (cross), ISOLATED_MARGIN or PORTFOLIO_MARGIN."""
    return str(_get("/v5/account/info", api_key, api_secret).get("marginMode") or "")


def ensure_margin_mode(api_key: str, api_secret: str) -> None:
    desired = "REGULAR_MARGIN" if settings.bot_margin_mode == "cross" else "ISOLATED_MARGIN"
    if margin_mode(api_key, api_secret) == desired:
        return
    result = _post("/v5/account/set-margin-mode", api_key, api_secret, {"setMarginMode": desired})
    reasons = result.get("reasons") or []
    if reasons:
        text = "; ".join(str(r.get("reasonMsg") or r.get("reasonCode")) for r in reasons)
        raise ExchangeError(f"Bybit would not switch the account to {settings.bot_margin_mode} margin: {text}")


def set_leverage(api_key: str, api_secret: str, symbol: str, leverage: float) -> None:
    try:
        _post("/v5/position/set-leverage", api_key, api_secret,
              {"category": "linear", "symbol": symbol, "buyLeverage": str(leverage), "sellLeverage": str(leverage)})
    except ExchangeError as error:
        if error.code != 110043:  # "leverage not modified": already set
            raise


def open_market(api_key: str, api_secret: str, symbol: str, side: str, qty: str, take_profit: str, stop_loss: str, link_id: str) -> str:
    """Market order with take-profit and stop-loss held by Bybit. Returns Bybit's order id.
    An empty take_profit places the stop loss only."""
    body = {
        "category": "linear", "symbol": symbol, "side": side, "orderType": "Market", "qty": qty,
        "positionIdx": 0, "orderLinkId": link_id,
        "takeProfit": take_profit, "stopLoss": stop_loss, "tpslMode": "Full",
        "tpOrderType": "Market", "slOrderType": "Market",
        "tpTriggerBy": settings.bot_trigger_price, "slTriggerBy": settings.bot_trigger_price,
    }
    if not take_profit:
        for field in ("takeProfit", "tpOrderType", "tpTriggerBy"):
            body.pop(field)
    result = _post("/v5/order/create", api_key, api_secret, body)
    return str(result.get("orderId") or "")


def taker_fee_rate(api_key: str, api_secret: str, symbol: str) -> float:
    try:
        rows = _get("/v5/account/fee-rate", api_key, api_secret,
                    {"category": "linear", "symbol": symbol}).get("list") or []
    except ExchangeError:
        # Bybit's demo trading service does not list /v5/account/fee-rate.
        # Demo accounts pay the standard non-VIP taker rate.
        if _site() == "demo trading":
            return settings.bybit_demo_taker_fee
        raise
    for row in rows:
        if row.get("symbol") == symbol:
            rate = float(row["takerFeeRate"])
            if 0 <= rate < 1:
                return rate
    raise ExchangeError(f"Bybit did not supply a valid taker fee for {symbol}.")


def set_take_profit(api_key: str, api_secret: str, symbol: str, target: str) -> None:
    try:
        _post("/v5/position/trading-stop", api_key, api_secret, {
            "category": "linear", "symbol": symbol, "positionIdx": 0, "tpslMode": "Full",
            "takeProfit": target, "tpTriggerBy": settings.bot_trigger_price,
        })
    except ExchangeError as error:
        if error.code != 34040:  # already set
            raise


def set_trailing_stop(api_key: str, api_secret: str, symbol: str, distance: str,
                      active_price: str, *, side: str) -> str:
    """Register the planned trail, or arm immediately if its activation was crossed."""
    path = "/v5/position/trading-stop"
    body = {"category": "linear", "symbol": symbol, "tpslMode": "Full", "positionIdx": 0,
            "trailingStop": distance}
    try:
        _post(path, api_key, api_secret, dict(body, activePrice=active_price))
        return "conditional"
    except ExchangeError as error:
        if error.code == 34040:  # same settings already registered
            return "conditional"
        if error.code != 10001 or "trailingprofit" not in error.message.lower():
            raise
        # The rejection may be stale by the time it reaches us. Check the same
        # contract's last trade, since mark price does not activate this trail.
        rows = _public("/v5/market/tickers", {"category": "linear", "symbol": symbol}).get("list") or []
        last = next((_number(row.get("lastPrice")) for row in rows if row.get("symbol") == symbol), 0)
        target = float(active_price)
        crossed = (side == "Buy" and last >= target) or (side == "Sell" and last <= target)
        if not math.isfinite(last) or last <= 0 or not crossed:
            raise

    # Omitting activePrice tells Bybit to start tracking from its current LTP.
    try:
        _post(path, api_key, api_secret, body)
    except ExchangeError as error:
        if error.code != 34040:
            raise
    return "immediate"


def entry_quote(symbol: str, *, with_depth: bool = False) -> dict:
    """Capture the top of the testnet order book immediately before submission. with_depth adds
    200 levels per side (price, size in coins) for exits that must clear their full quantity."""
    book = _public("/v5/market/orderbook", {"category": "linear", "symbol": symbol, "limit": 200 if with_depth else 1},
                   timeout=2 if with_depth else 1)
    try:
        bid, ask = float(book["b"][0][0]), float(book["a"][0][0])
        ts = int(book["ts"])
        if book.get("s") != symbol or not 0 < bid < ask or not math.isfinite(ask) or ts <= 0:
            raise ValueError
    except (ValueError, TypeError, IndexError, KeyError, OverflowError):
        raise ExchangeError("Invalid top-of-book snapshot.") from None
    quote = {"bid": bid, "ask": ask, "exchange_ms": ts, "received_ms": time.time_ns() // 1_000_000}
    if with_depth:
        quote["depth"] = {"bids": book["b"], "asks": book["a"], "mark": None}
    return quote


def open_limit(api_key: str, api_secret: str, symbol: str, side: str, qty: str, price: str,
               take_profit: str, stop_loss: str, link_id: str) -> str:
    """Post-only limit with exchange-held TP/SL. Crossing orders are cancelled by Bybit."""
    result = _post("/v5/order/create", api_key, api_secret, {
        "category": "linear", "symbol": symbol, "side": side, "orderType": "Limit", "qty": qty,
        "price": price, "timeInForce": "PostOnly", "positionIdx": 0, "orderLinkId": link_id,
        "takeProfit": take_profit, "stopLoss": stop_loss, "tpslMode": "Full",
        "tpOrderType": "Market", "slOrderType": "Market",
        "tpTriggerBy": settings.bot_trigger_price, "slTriggerBy": settings.bot_trigger_price,
    })
    return str(result.get("orderId") or "")


def order_state(api_key: str, api_secret: str, symbol: str, link_id: str) -> dict | None:
    """status (Bybit orderStatus), filled_qty and avg_price of one order, or None if Bybit has no record."""
    params = {"category": "linear", "symbol": symbol, "orderLinkId": link_id}
    rows = _get("/v5/order/realtime", api_key, api_secret, params).get("list") or []
    if not rows:  # finished orders can drop out of the real-time list
        rows = _get("/v5/order/history", api_key, api_secret, params).get("list") or []
    for row in rows:
        if row.get("orderLinkId") == link_id:
            return {"status": str(row.get("orderStatus") or ""),
                    "filled_qty": _number(row.get("cumExecQty")),
                    "avg_price": _number(row.get("avgPrice")),
                    "reject_reason": row.get("rejectReason"), "cancel_type": row.get("cancelType")}
    return None


def entry_executions(api_key: str, api_secret: str, symbol: str, link_id: str) -> list[dict]:
    """Actual entry fills, deduplicated across pages; fees are exchange-reported."""
    rows = _pages("/v5/execution/list", api_key, api_secret,
                  {"category": "linear", "orderLinkId": link_id, "limit": 100})
    return list({row["execId"]: {
        "id": row["execId"], "qty": _number(row.get("execQty")),
        "price": _number(row.get("execPrice")), "fee": _number(row["execFee"]),
        "fee_currency": row.get("feeCurrency") or "USDT", "is_maker": row.get("isMaker"),
        "fee_rate": row.get("feeRate"), "time": row.get("execTime"),
    } for row in rows if row.get("execId") and row.get("orderLinkId") == link_id
        and row.get("symbol") == symbol and row.get("execType") == "Trade"
        and row.get("execFee") not in (None, "")}.values())


def order_executions(api_key: str, api_secret: str, symbol: str, order_id: str) -> list[dict]:
    """Fills of one order by its exchange order id (e.g. a trend half close). Bybit Demo can
    leave the execution list empty for hours, so a filled order's own totals stand in."""
    rows = _pages("/v5/execution/list", api_key, api_secret,
                  {"category": "linear", "symbol": symbol, "orderId": order_id, "limit": 100})
    if not rows:
        orders = _get("/v5/order/history", api_key, api_secret,
                      {"category": "linear", "symbol": symbol, "orderId": order_id}).get("list") or []
        return [{"id": row["orderId"], "qty": _number(row["cumExecQty"]), "price": _number(row["avgPrice"]),
                 "fee": _number(row["cumExecFee"]), "fee_currency": "USDT", "time": row["updatedTime"]}
                for row in orders if str(row.get("orderId")) == str(order_id) and row.get("symbol") == symbol
                and row.get("orderStatus") == "Filled" and row.get("cumExecFee") not in (None, "")
                and row.get("avgPrice") not in (None, "", "0")]
    return list({row["execId"]: {
        "id": row["execId"], "qty": _number(row.get("execQty")),
        "price": _number(row.get("execPrice")), "fee": _number(row["execFee"]),
        "fee_currency": row.get("feeCurrency") or "USDT", "time": row.get("execTime"),
    } for row in rows if row.get("execId") and str(row.get("orderId")) == str(order_id)
        and row.get("symbol") == symbol and row.get("execType") == "Trade"
        and row.get("execFee") not in (None, "")}.values())


def cancel_order(api_key: str, api_secret: str, symbol: str, link_id: str) -> None:
    """Cancel an open order. An order that already finished is not an error."""
    try:
        _post("/v5/order/cancel", api_key, api_secret,
              {"category": "linear", "symbol": symbol, "orderLinkId": link_id})
    except ExchangeError as error:
        if error.code != 110001:  # order does not exist or is too late to cancel
            raise


def close_market(api_key: str, api_secret: str, symbol: str, position_side: str, qty: str, link_id: str) -> str:
    """Close a position with a reduce-only market order on the other side."""
    result = _post("/v5/order/create", api_key, api_secret, {
        "category": "linear", "symbol": symbol, "side": "Sell" if position_side == "Buy" else "Buy",
        "orderType": "Market", "qty": qty, "positionIdx": 0, "reduceOnly": True, "orderLinkId": link_id,
    })
    return str(result.get("orderId") or "")


def open_positions(api_key: str, api_secret: str) -> list[dict]:
    """Open USDT perpetual positions: symbol, side, size, entry_price, mark_price, leverage, unrealised_pnl."""
    return _positions(api_key, api_secret)


def funding_events(symbol, start_ms, close_ms):
    """Scheduled settlement timestamps during the trade, or None for incomplete history."""
    hour_ms = 3600000
    if start_ms % hour_ms and start_ms // hour_ms == close_ms // hour_ms:
        return []
    params = {"category": "linear", "symbol": symbol}
    history = _public("/v5/market/funding/history", dict(
        params, startTime=max(0, start_ms - 24 * hour_ms),
        endTime=min(int(time.time() * 1000), close_ms + 24 * hour_ms), limit=200))
    times = [int(row["fundingRateTimestamp"]) for row in history.get("list") or []
             if row.get("symbol") == symbol and row.get("fundingRateTimestamp")]
    if not times or min(times) >= start_ms:
        return None
    events = sorted({t for t in times if start_ms <= t <= close_ms})
    if max(times) > close_ms:
        return events

    # For a recent close, the next settlement is still in the future.
    # Check its published interval against the last actual settlement.
    tickers = _public("/v5/market/tickers", params).get("list") or []
    ticker = next((row for row in tickers if row.get("symbol") == symbol), {})
    next_ms = int(ticker.get("nextFundingTime") or 0)
    interval = int(ticker.get("fundingIntervalHour") or 0) * hour_ms
    if interval > 0 and max(times) + interval == next_ms and close_ms < next_ms:
        return events
    return None


def funding_exposure(key, secret, entry, exits, events):
    """Reconstruct the quantity held at each settlement from matched orders and fills."""
    sizes = dict.fromkeys(events, Decimal(0))
    for order in [entry, *exits]:
        end = int(order["updatedTime"])
        start = int(order.get("createdTime") or end)
        qty = Decimal(order["cumExecQty"])
        sign = 1 if order is entry else -1
        fills = [(end, qty)]
        overlapping = [moment for moment in events if start <= moment <= end]
        if overlapping:
            rows = _pages("/v5/execution/list", key, secret, {
                "category": "linear", "symbol": entry["symbol"], "orderId": order["orderId"],
                "startTime": start, "endTime": end, "limit": 100})
            executions = {r["execId"]: r for r in rows if r.get("execId") and r.get("execType") == "Trade"
                          and r.get("orderId") == order["orderId"] and r.get("symbol") == entry["symbol"]}
            if executions:
                fills = [(int(r["execTime"]), Decimal(r["execQty"])) for r in executions.values()]
                if sum(q for _, q in fills) != qty:
                    return None
            else:
                # A triggered IOC market order fills at activation. Its creation may be much earlier.
                market_fill = (order.get("orderType") == "Market" and order.get("timeInForce") == "IOC"
                               and order.get("orderStatus") == "Filled")
                if not market_fill or any(end - moment <= 5000 for moment in overlapping):
                    return None
        for moment in events:
            if any(t == moment for t, _ in fills):
                return None
            sizes[moment] += sign * sum(q for t, q in fills if t < moment)
    if any(size < 0 or size > Decimal(entry["cumExecQty"]) for size in sizes.values()):
        return None
    return {moment: size for moment, size in sizes.items() if size > 0}


def estimated_funding(symbol, side, sizes):
    """Estimate each missing account payment using its open quantity and settlement-minute mark."""
    history = _public("/v5/market/funding/history", {
        "category": "linear", "symbol": symbol, "startTime": min(sizes), "endTime": max(sizes), "limit": 200})
    rates = {int(r["fundingRateTimestamp"]): Decimal(r["fundingRate"]) for r in history.get("list") or []
             if r.get("symbol") == symbol and r.get("fundingRate") not in (None, "")}
    sign = Decimal(1 if side == "Buy" else -1)
    total, details = Decimal(0), []
    for moment, size in sizes.items():
        if moment not in rates:
            return None
        bars = _public("/v5/market/mark-price-kline", {
            "category": "linear", "symbol": symbol, "interval": "1", "start": moment, "end": moment, "limit": 1,
        }).get("list") or []
        bar = next((b for b in bars if int(b[0]) == moment), None)
        if bar is None or Decimal(bar[1]) <= 0:
            return None
        mark = Decimal(bar[1])  # mark price at the settlement minute's open
        amount = -sign * rates[moment] * size * mark
        total += amount
        details.append({"time_ms": moment, "qty": float(size), "rate": float(rates[moment]),
                        "mark": float(mark), "amount": float(round(amount, 6))})
    return {"funding": float(round(total, 6)), "events": details}


def trade_funding(key, secret, entry, exits, sizes):
    """Match each available signed payment. Conflicting account records need another reconciliation."""
    start, end = int(entry["createdTime"]), int(exits[-1]["updatedTime"])
    rows = _pages("/v5/account/transaction-log", key, secret, {
        "accountType": "UNIFIED", "category": "linear", "currency": "USDT",
        "type": "SETTLEMENT", "startTime": start, "endTime": end, "limit": 50,
    })
    amounts = {}
    for row in rows:
        if row.get("symbol") != entry["symbol"] or row.get("type") != "SETTLEMENT":
            continue
        timestamp = int(row["transactionTime"])
        if (timestamp not in sizes or timestamp in amounts or row.get("side") != entry["side"]
                or row.get("currency") != "USDT" or row.get("funding") in (None, "")
                or abs(Decimal(row.get("size") or "0")) != sizes[timestamp]):
            return None
        amounts[timestamp] = Decimal(row["funding"])
    return amounts


def order_trading_fee(key, secret, order, window):
    detail = order.get("cumFeeDetail") or {}
    if detail and set(detail) != {"USDT"}:
        return None
    fee = detail.get("USDT") if detail else order.get("cumExecFee")
    if fee not in (None, ""):
        return Decimal(fee)
    # Recover missing order-level fees from the actual executions; partial
    # pages or fills without a fee cannot establish a final net result.
    order_id = order["orderId"]
    rows = _pages("/v5/execution/list", key, secret, dict(window, orderId=order_id))
    fills = {r["execId"]: r for r in rows if r.get("execId") and r.get("orderId") == order_id
             and r.get("execType") == "Trade" and r.get("symbol") == order["symbol"]}
    if sum(Decimal(r.get("execQty") or "0") for r in fills.values()) != Decimal(order["cumExecQty"]):
        return None
    if any(r.get("execFee") in (None, "") or (r.get("feeCurrency") or "USDT") != "USDT" for r in fills.values()):
        return None
    return sum(Decimal(r["execFee"]) for r in fills.values())


def trade_settlement(key, secret, symbol, side, qty, link_id, end_ms, *, opened_ms=None):
    """Match this bot entry to its closing orders before reading any P&L."""
    path = "/v5/order/history"
    params = {"category": "linear", "symbol": symbol}
    lookup = dict(params, orderLinkId=link_id)
    if opened_ms is not None:
        # An order may rest before it fills. Anchor retries to the original trade,
        # even after it falls outside the exchange's default recent-history window.
        lookup.update(startTime=max(0, opened_ms - 86400000), endTime=min(end_ms, opened_ms + 86400000))
    entries = _get(path, key, secret, lookup).get("list") or []
    entry = next((r for r in entries if r.get("orderLinkId") == link_id and
                  r.get("side") == side and r.get("symbol") == symbol), None)
    if entry is None or Decimal(entry.get("cumExecQty") or "0") != Decimal(str(qty)):
        return None
    start = int(entry["createdTime"])
    if not 0 <= end_ms - start < 7 * 86400000:
        return None
    window = dict(params, startTime=start, endTime=end_ms, limit=50)
    orders = _pages(path, key, secret, window)
    if len(orders) >= MAX_PAGES * window["limit"]:
        return None  # history may be incomplete
    exits = []
    filled = Decimal(0)
    unique_orders = {r["orderId"]: r for r in orders}
    for row in sorted(unique_orders.values(), key=lambda r: int(r["updatedTime"])):
        if (row["orderId"] == entry["orderId"] or row["symbol"] != symbol or
                row.get("positionIdx") != entry.get("positionIdx") or
                int(row["updatedTime"]) < int(entry["createdTime"])):
            continue
        size = Decimal(row.get("cumExecQty") or "0")
        if not size:
            continue
        if row["side"] == side or row["orderStatus"] not in (
                "Filled", "Cancelled", "PartiallyFilledCanceled"):
            return None  # an intervening fill makes attribution ambiguous
        exits.append(row)
        filled += size
        if filled >= Decimal(str(qty)):
            break
    if filled != Decimal(str(qty)):
        return None
    value = sum(Decimal(r["cumExecValue"]) for r in exits)
    reason = {"TrailingStop": "trailing_stop", "TakeProfit": "take_profit",
              "StopLoss": "stop_loss"}.get(exits[-1].get("stopOrderType"))
    matched = {"exit_price": float(value / filled), "closed_ms": int(exits[-1]["updatedTime"]),
               "reason": reason, "exit_order_ids": [r["orderId"] for r in exits]}
    try:
        # The ledger may post after the final order update. Match by exit ID, even on later retries.
        ledger_window = dict(window, endTime=min(int(time.time() * 1000), start + 7 * 86400000 - 1,
                                                 matched["closed_ms"] + 86400000))
        ledger = {r["orderId"]: r for r in _pages("/v5/position/closed-pnl", key, secret, ledger_window)}
    except ExchangeError:
        ledger = {}  # order history can independently establish the result
    if all(r["orderId"] in ledger and ledger[r["orderId"]].get("closedPnl") not in (None, "")
           and Decimal(ledger[r["orderId"]].get("closedSize") or "0") == Decimal(r["cumExecQty"])
           for r in exits):
        pnl = sum(Decimal(ledger[r["orderId"]]["closedPnl"]) for r in exits)
        return {**matched, "pnl": float(round(pnl, 4)), "source": "closed_pnl"}

    if not all(r.get("reduceOnly") is True for r in exits):
        return None
    fees = Decimal(0)
    for row in [entry, *exits]:
        try:
            fee = order_trading_fee(key, secret, row, window)
        except ExchangeError:
            fee = None
        if fee is None:
            return {**matched, "pnl": None, "waiting_for": "fees"}
        fees += fee
    gross = value - Decimal(entry["cumExecValue"])
    before_funding = (gross if side == "Buy" else -gross) - fees
    pending = {**matched, "pnl": None, "before_funding": float(round(before_funding, 4)),
               "waiting_for": "funding"}
    try:
        events = funding_events(symbol, start, matched["closed_ms"])
        if events is None:
            return pending
        sizes = funding_exposure(key, secret, entry, exits, events) if events else {}
        if sizes is None:
            return pending
        payments = trade_funding(key, secret, entry, exits, sizes) if sizes else {}
        if payments is None:
            return pending
        funding = sum(payments.values(), Decimal(0))
        missing = {moment: size for moment, size in sizes.items() if moment not in payments}
        if missing:
            estimate = estimated_funding(symbol, side, missing)
            if estimate is None:
                return pending
            funding += Decimal(str(estimate["funding"]))
            return {**matched, "pnl": float(round(before_funding + funding, 4)),
                    "before_funding": pending["before_funding"], "source": "order_fills_estimated_funding",
                    "funding_estimated": True, "funding_events": estimate["events"], "funding": float(funding)}
    except ExchangeError:
        return pending
    return {**matched, "pnl": float(round(before_funding + funding, 4)),
            "source": "order_fills", "funding": float(funding)}


def chart_candles(symbol: str, interval: str, end_ms: int | None):
    params = {"category": "linear", "symbol": symbol, "interval": interval, "limit": 180}
    if end_ms is not None:
        params["end"] = end_ms
    rows = _public("/v5/market/kline", params)["list"]
    return [{"time": int(row[0]) // 1000, "open": float(row[1]), "high": float(row[2]),
             "low": float(row[3]), "close": float(row[4])} for row in reversed(rows)]


def chart_trigger(key, secret, trade):
    """Use the exchange's trigger, scoped to this position's side and lifetime."""
    params = {"category": "linear", "symbol": trade.symbol, "limit": 50}
    historical = trade.status == "closed"
    since = int(trade.opened_at.timestamp() * 1000)
    if historical:
        end = int(trade.closed_at.timestamp() * 1000)
        params.update(startTime=max(since - 60000, end - 6 * 86400000), endTime=end)
    rows = _get("/v5/order/history" if historical else "/v5/order/realtime",
                key, secret, params).get("list") or []
    side = "Sell" if trade.side == "Buy" else "Buy"
    for row in sorted(rows, key=lambda r: int(r.get("updatedTime") or 0), reverse=True):
        if (row.get("stopOrderType") in ("TrailingStop", "TrailingProfit") and row.get("side") == side
                and int(row.get("updatedTime") or 0) >= since - 1000
                and (not historical or row.get("orderStatus") == "Filled")):
            return _number(row.get("triggerPrice")) or None
    return None
