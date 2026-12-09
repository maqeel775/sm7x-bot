"""Common behaviour for the WEEX simulation and BingX VST perpetual clients."""
import json
import math
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

from app.exchanges.base import ExchangeError


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request_json(name, url, method="GET", headers=None, body=None, *, timeout=8):
    request = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        # Signed URLs and exchange messages may contain credential material.
        raise ExchangeError(f"{name} rejected the request (HTTP {exc.code}).", 502, exc.code) from None
    except (OSError, ValueError) as exc:
        raise ExchangeError(f"{name} did not return a valid response.", 502) from None


def safe_reason(text) -> str:
    """The exchange's own explanation, shortened and with anything that could be
    credential material (links, long tokens such as keys or signatures) removed."""
    if not isinstance(text, str):
        return ""
    text = " ".join(text.split())[:160]
    text = re.sub(r"https?://\S+", "[link]", text)
    text = re.sub(r"[A-Za-z0-9+/=_-]{20,}", "[hidden]", text)
    return text.strip(" .")


def flag(value):
    return str(value).lower() in ("true", "1")


def permission(info, field):
    value = info.get(field) if isinstance(info, dict) else None
    if str(value).lower() not in ("true", "false", "0", "1"):
        raise ExchangeError(f"The exchange could not confirm key permission {field}.")
    return flag(value)


def quotes(rows, *, require_timestamp=False):
    now = int(time.time() * 1000)
    result = {}
    for r in rows:
        try:
            symbol = r["symbol"].replace("-", "")
            ts = int(r.get("time") or r.get("closeTime") or 0)
            bid, ask = float(r.get("bidPrice") or 0), float(r.get("askPrice") or 0)
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        if 0 < bid <= ask and math.isfinite(ask) and ((not ts and not require_timestamp) or -3000 <= now-ts <= 60_000):
            result[symbol] = (bid, ask)
    return result


class DemoPerpetual:
    @staticmethod
    def _site():
        return "demo trading"

    def account_uid(self, key, secret):
        """The exchange account the key belongs to; None where the exchange has no such endpoint (WEEX simulation)."""
        return None

    def top_symbols(self, count, allowed):
        rows = [dict(symbol=r["symbol"].replace("-", ""), turnover=float(r.get("quoteVolume") or 0),
                     price=float(r.get("lastPrice") or 0)) for r in self.tickers()]
        return sorted((r for r in rows if r["symbol"] in allowed and r["turnover"] > 0 and r["price"] > 0),
                      key=lambda r: -r["turnover"])[:count]

    def candles(self, symbol, interval, limit, now_ms=None):
        cutoff = now_ms or int(time.time()*1000)
        return [r for r in self.bars(symbol, interval, limit+1, None)
                if r[0]+int(interval)*60000 <= cutoff][-limit:]

    def chart_candles(self, symbol, interval, end_ms):
        return [dict(time=r[0]//1000, open=r[1], high=r[2], low=r[3], close=r[4])
                for r in self.bars(symbol, interval, 180, end_ms) if end_ms is None or r[0] <= end_ms]

    def account_summary(self, key, secret, day_start_ms, history=False):
        equity, available = self.trading_balance(key, secret)
        return dict(account=dict(network=self._site(), account_type="Demo futures"), network=self._site(), balance=dict(total_equity=equity, available=available,
                    account="Demo futures"), positions=self.open_positions(key, secret), notes=[],
                    updated_at=datetime.now(timezone.utc).isoformat())

    def open_limit(self, key, secret, symbol, side, qty, price, take_profit, stop_loss, link_id):
        return self.order(key, secret, symbol, side, qty, link_id, price=price, tp=take_profit, sl=stop_loss)

    def open_market(self, key, secret, symbol, side, qty, take_profit, stop_loss, link_id):
        return self.order(key, secret, symbol, side, qty, link_id, tp=take_profit, sl=stop_loss)

    def close_market(self, key, secret, symbol, position_side, qty, link_id):
        return self.order(key, secret, symbol, position_side, qty, link_id, closing=True)

    def entry_executions(self, key, secret, symbol, order_id):
        return self.fills(key, secret, symbol, order_id=order_id)

    def order_executions(self, key, secret, symbol, order_id):
        return self.fills(key, secret, symbol, order_id=order_id)

    def trade_settlement(self, key, secret, symbol, side, qty, order_id, end_ms, *, opened_ms):
        entry = self.entry_executions(key, secret, symbol, order_id)
        if not entry or any(f["side"] != side or f["order_id"] != str(order_id) for f in entry):
            return None
        # The exchange may fill less than was asked, e.g. BingX demo INJ trades in whole lots while
        # its contract list allows 3 decimals. Settle the quantity that actually filled.
        filled = sum(f["qty"] for f in entry)
        if not 0 < filled <= qty * (1 + 1e-9):
            return None
        qty = filled
        start = min(f["time"] for f in entry)
        history = self.fills(key, secret, symbol, start=start, end=end_ms)
        exits = []
        position_side = "LONG" if side == "Buy" else "SHORT"
        for f in sorted(history, key=lambda f: (f["time"], f["id"])):
            if f["order_id"] == str(order_id) or f["time"] < start:
                continue
            if f["position_side"] not in ("BOTH", position_side):
                continue
            if f["side"] == side:
                return None  # ambiguous overlapping exposure; do not guess
            exits.append(f)
            if sum(x["qty"] for x in exits) >= qty*(1-1e-10):
                break
        if not exits or not math.isclose(sum(f["qty"] for f in exits), qty):
            return None
        if any(f["fee_currency"] not in ("USDT", "VST") for f in entry+exits):
            return None
        closed = max(f["time"] for f in exits)
        funding = self.funding(key, secret, symbol, start, closed)
        if all(f["realized"] is not None for f in exits):
            gross = sum(f["realized"] for f in exits)
        else:
            direction = 1 if side == "Buy" else -1
            gross = direction * (sum(f["qty"] * f["price"] for f in exits)
                                 - sum(f["qty"] * f["price"] for f in entry))
        net = gross - sum(f["fee"] for f in entry+exits)
        return dict(exit_price=sum(f["price"]*f["qty"] for f in exits)/qty, closed_ms=closed, qty=qty,
                    reason=None, pnl=net+funding, funding=funding, before_funding=net,
                    exit_order_ids=sorted({f["order_id"] for f in exits}), source=self.NAME)

    def chart_trigger(self, key, secret, trade):
        return (trade.signal or {}).get("trailing", {}).get("trigger")


def order_state(row):
    states = {"FILLED": "Filled", "CANCELLED": "Cancelled", "CANCELED": "Cancelled",
              "FAILED": "Rejected", "REJECTED": "Rejected", "EXPIRED": "Cancelled"}
    return dict(status=states.get(row["status"], row["status"]), filled_qty=float(row["executedQty"] or 0),
                avg_price=float(row.get("avgPrice") or 0), reject_reason=row.get("errorCode"))


def accepted(name, row):
    order_id = row.get("orderId") or row.get("orderID")
    if row.get("success") is False or not order_id:
        raise ExchangeError(f"{name} did not confirm the order.")
    return str(order_id)


def interval_name(interval):
    return {"60": "1h", "240": "4h"}.get(str(interval), f"{interval}m")
