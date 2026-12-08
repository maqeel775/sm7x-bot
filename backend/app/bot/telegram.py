"""Telegram Bot API: send messages and read /start link codes.

Set TELEGRAM_BOT_TOKEN in backend/.env (from @BotFather). Without it, nothing is
sent and the bot keeps trading; the event log records that Telegram is not set up.
"""

import json
import urllib.error
import urllib.request

from app.bot import trend
from app.config import settings

API = "https://api.telegram.org"
TIMEOUT_SECONDS = 10
_username_cache: dict[str, str] = {}


class TelegramError(Exception):
    pass


def configured() -> bool:
    return bool(settings.telegram_bot_token.strip())


def _call(method: str, params: dict | None = None, *, timeout: float = TIMEOUT_SECONDS) -> dict | list:
    token = settings.telegram_bot_token.strip()
    if not token:
        raise TelegramError("Telegram is not set up: TELEGRAM_BOT_TOKEN is empty.")
    request = urllib.request.Request(
        f"{API}/bot{token}/{method}",
        data=json.dumps(params or {}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read())
    except urllib.error.HTTPError as error:
        try:
            description = json.loads(error.read()).get("description", "")
        except ValueError:
            description = ""
        raise TelegramError(f"Telegram refused {method} ({error.code}) {description}".strip()) from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        raise TelegramError("Could not reach Telegram.") from None
    if not data.get("ok"):
        raise TelegramError(f"Telegram refused {method}: {data.get('description', '')}")
    return data.get("result")


def bot_username() -> str:
    """The bot's @username, for t.me links."""
    token = settings.telegram_bot_token.strip()
    if token not in _username_cache:
        _username_cache[token] = str(_call("getMe").get("username") or "")
    return _username_cache[token]


def send(chat_id: str, text: str) -> None:
    _call("sendMessage", {"chat_id": chat_id, "text": text, "disable_web_page_preview": True})


def updates(offset: int) -> list[dict]:
    """New messages to the bot since offset (no waiting)."""
    result = _call("getUpdates", {"offset": offset, "timeout": 0, "allowed_updates": ["message"]}, timeout=3)
    return result if isinstance(result, list) else []


# ---- message texts -----------------------------------------------------------

def _price(value: float | None) -> str:
    if value is None:
        return "unknown"
    return f"{value:,.8f}".rstrip("0").rstrip(".") if value < 1 else f"{value:,.4f}".rstrip("0").rstrip(".")


def _side(side: str) -> str:
    return "LONG" if side == "Buy" else "SHORT"


def _on(trade) -> str:
    """' on <exchange>' so a user can tell which exchange an alert is about."""
    name = getattr(trade, "exchange_name", None)
    return f" on {name}" if name else ""


def with_account(text: str, name: str | None) -> str:
    """'SM7X · <account name> ...' so alerts from several accounts in one chat are told apart."""
    name = " ".join(name.split())[:40] if isinstance(name, str) else ""
    if not name or not text.startswith("SM7X "):
        return text
    return f"SM7X · {name} {text[5:]}"


def _label(signal) -> str:
    """Client messages never name the strategy."""
    return "SM7X"


def opened_text(trade) -> str:
    signal = trade.signal or {}
    if signal.get("strategy") in trend.FOUR_HOUR_STRATEGIES or signal.get("floating_tp"):
        profit = "Exit: managed automatically"
    else:
        profit = f"Take profit: {_price(trade.take_profit)}"
    label = _label(signal)
    return (
        f"{label} opened {_side(trade.side)} {trade.symbol}{_on(trade)}\n"
        f"Price: {_price(trade.entry_price)}\n"
        f"Size: {trade.qty:g} ({trade.leverage}x, margin {trade.margin:,.2f} USDT)\n"
        f"{profit} · Stop: {_price(trade.stop_loss)}"
        + ("" if trade.network == "main site" else f"\n({trade.network})")
    )


REASONS = {
    "take_profit": "take profit",
    "stop_loss": "stop loss",
    "time_limit": "time limit",
    "trailing_stop": "protected exit",
    "stopped": "bot stopped",
    "trend_flip": "automatic exit",
    "isolated_margin": "safety close",
    "breakeven_stop": "protected exit",
    "rest_profit": "profit taken",
    "profit_target": "profit taken",
    "closed_on_bybit": "closed on the exchange",
}


def _reason(trade) -> str:
    if trade.exit_reason in ("rest_profit", "profit_target") and trade.pnl is not None and trade.pnl < 0:
        return "closed"
    if trade.exit_reason == "closed_on_bybit" and getattr(trade, "exchange_name", None):
        return f"closed on {trade.exchange_name}"
    return REASONS.get(trade.exit_reason, trade.exit_reason or "closed")


def closed_text(trade, minutes_held: int) -> str:
    pnl = "unknown" if trade.pnl is None else f"{trade.pnl:+,.2f} USDT"
    return (
        f"{_label(trade.signal or {})} closed "
        f"{_side(trade.side)} {trade.symbol}{_on(trade)}\n"
        f"Price: {_price(trade.exit_price)} (entry {_price(trade.entry_price)})\n"
        f"PnL: {pnl}\n"
        f"Reason: {_reason(trade)} · held {minutes_held} min"
        + ("" if trade.network == "main site" else f"\n({trade.network})")
    )


def summary_text(day: str, closed: int, wins: int, losses: int, pnl: float, exchange: str | None = None,
                 entries: int | None = None, target: int = 0) -> str:
    """Closed trades and P&L cover the same trades: those that closed on `day`."""
    venue = f" ({exchange})" if exchange else ""
    text = (f"SM7X daily summary for {day}{venue}\nClosed trades: {closed} ({wins} won, {losses} lost)"
            f"\nPnL: {pnl:+,.2f} USDT")
    if entries is not None:
        text += f"\nNew entries: {entries} (target {target})" if target > 0 else f"\nNew entries: {entries}"
        if 0 < target and entries < target:
            text += f"\nBelow the target of {target} entries: few setups matched the rules."
    return text
