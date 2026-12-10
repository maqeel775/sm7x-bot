"""Bot routes: status, start, stop, trade history, and linking Telegram.

The trading itself runs in the worker (python -m app.bot); these routes only
change what the worker should do and report what it has done.
"""

import re
import secrets
from functools import lru_cache
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app import key_guard, subscriptions
from app.bot import telegram, trend
from app.bot.statistics import day_bounds, daily_stats, history_days, period_stats, report_bounds, trade_scope
from app.config import settings
from app.crypto import KeyStoreError, decrypt
from app.database import get_db
from app.deps import get_current_user
from app.exchanges import ExchangeError, bybit
from app.exchanges.registry import CLIENTS
from app.models import Bot, BotEvent, BotTrade, ExchangeConnection, TelegramLink, User

router = APIRouter(tags=["bot"])

ACTIVE = ("open", "closing")


def _bot(db: Session, user: User) -> Bot:
    bot = db.scalar(select(Bot).where(Bot.user_id == user.id))
    if bot is None:
        bot = Bot(user_id=user.id, status="stopped")
        db.add(bot)
        db.flush()
    return bot


def connected_name(db, user):
    return db.scalar(select(ExchangeConnection.exchange_name).where(ExchangeConnection.user_id == user.id))


def _today_start() -> datetime:
    return day_bounds()[0]


def _trade(t: BotTrade) -> dict:
    settlement = (t.signal or {}).get("settlement") or {}
    trailing = (t.signal or {}).get("trailing") or {}
    risk = (t.signal or {}).get("risk") or {}
    return {
        "id": t.id, "exchange_name": t.exchange_name, "symbol": t.symbol, "side": t.side, "qty": t.qty, "leverage": t.leverage, "margin": t.margin,
        "strategy": {"trend_supertrend_4h": "trend", "donchian_4h": "donchian", "trend_supertrend_1h": "trend",
                     "donchian_1h": "donchian", "thrust_1h": "donchian"}.get((t.signal or {}).get("strategy"), "main"),
        "entry_price": t.entry_price, "exit_price": t.exit_price,
        "take_profit": None if (t.signal or {}).get("floating_tp") or trend.is_trend(t) else t.take_profit,
        "profit_milestone": t.take_profit, "floating_tp": bool((t.signal or {}).get("floating_tp")), "stop_loss": t.stop_loss,
        "trailing": {k: trailing[k] for k in ("active_price", "distance", "immediate") if k in trailing} or None,
        "risk": {"estimated_loss_usdt": risk["estimated_loss_usdt"]} if "estimated_loss_usdt" in risk else None,
        "settlement_wait": settlement.get("waiting_for"), "pnl_before_funding": settlement.get("before_funding"),
        "funding_estimated": bool(settlement.get("funding_estimated")),
        "breakeven": ({"trigger": trend_state["one_r"], "level": trend_state["breakeven"], "armed": bool(trend_state.get("armed")),
                       "half_done": bool(trend_state.get("half_done")) and not trend_state.get("half_skipped")}
                      if (trend_state := (t.signal or {}).get("trend")) and "one_r" in trend_state else None),
        "booked_pnl": ((t.signal or {}).get("trend") or {}).get("half_pnl"),
        "booked_at": ((t.signal or {}).get("trend") or {}).get("half_booked_at"),
        "pnl": t.pnl, "status": t.status, "exit_reason": t.exit_reason, "network": t.network,
        "opened_at": t.opened_at, "closed_at": t.closed_at,
    }


def _closed_row(t: BotTrade) -> dict:
    """A closed trade; after a trend half close it shows only the rest, which the half row completes."""
    row = _trade(t)
    state = (t.signal or {}).get("trend") or {}
    half, half_qty = state.get("half_pnl"), state.get("half_qty")
    if half is not None and half_qty and t.qty > half_qty:
        rest = t.qty - half_qty
        row.update(qty=rest, booked_pnl=None, part="rest",
                   pnl=None if t.pnl is None else round(t.pnl - half, 4),
                   pnl_before_funding=(None if row["pnl_before_funding"] is None
                                       else round(row["pnl_before_funding"] - half, 4)))
        if t.exit_price is not None and state.get("half_exit_price"):
            row["exit_price"] = (t.exit_price * t.qty - state["half_exit_price"] * half_qty) / rest
    return row


def _half_rows(db: Session, user_id: int, venue, start: datetime, end: datetime) -> list[dict]:
    """Trend half closes booked in [start, end), listed as closed trades of their own."""
    rows = []
    trades = db.scalars(select(BotTrade).where(
        *trade_scope(user_id, venue), BotTrade.opened_at < end,
        BotTrade.signal["strategy"].as_string().in_(trend.FOUR_HOUR_STRATEGIES))).all()
    for t in trades:
        state = (t.signal or {}).get("trend") or {}
        if state.get("half_pnl") is None or not state.get("half_booked_at"):
            continue
        when = datetime.fromisoformat(state["half_booked_at"])
        when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
        if start <= when < end:
            row = _trade(t)
            row.update(id=f"{t.id}-half", qty=state.get("half_qty"), exit_price=state.get("half_exit_price"),
                       pnl=state["half_pnl"], status="closed", exit_reason="half_profit", closed_at=when,
                       booked_pnl=None, settlement_wait=None, pnl_before_funding=None,
                       funding_estimated=False, part="half")
            rows.append(row)
    return rows


def _closed_rows(db, user_id, venue, start, end, closed, offset) -> list[dict]:
    rows = [_closed_row(t) for t in closed]
    if offset == 0:  # half closes are few; the first page lists all of the period's
        rows += _half_rows(db, user_id, venue, start, end)
        rows.sort(key=lambda r: r["closed_at"] if r["closed_at"].tzinfo else r["closed_at"].replace(tzinfo=timezone.utc),
                  reverse=True)
    return rows


def _rules() -> dict:
    return {
        "pairs": settings.bot_universe_size, "max_positions": settings.bot_max_positions,
        "risk_percent": settings.bot_risk_percent,
        "risk_slippage_percent": settings.bot_risk_slippage_percent,
        "exit_policy": settings.bot_exit_policy,
        "entry_order": settings.bot_entry_order, "trend_confirm_minutes": settings.bot_trend_confirm_minutes,
        "margin_mode": settings.bot_margin_mode, "sizing_mode": settings.bot_sizing_mode,
        "margin_percent": settings.bot_margin_percent, "leverage": settings.bot_leverage,
        "max_hold_minutes": settings.bot_max_hold_minutes, "min_trades_per_day": settings.bot_min_trades_per_day,
        "net_take_profit_percent": settings.bot_net_take_profit_percent,
        "exit_cost_buffer_percent": settings.bot_exit_cost_buffer_percent,
        "trailing_lock_percent": settings.bot_trailing_lock_percent,
        "trailing_profit": settings.bot_trailing_profit,
        "take_profit_atr": settings.bot_take_profit_atr, "stop_loss_atr": settings.bot_stop_loss_atr,
        "strategy": settings.bot_strategy, "candle_minutes": settings.bot_candle_minutes,
        "min_take_profit_percent": settings.bot_min_take_profit_percent,
        "min_stop_loss_percent": settings.bot_min_stop_loss_percent,
        "trigger_price": settings.bot_trigger_price,
        "trailing_activate_percent": settings.bot_trailing_activate_percent,
        "trailing_distance_percent": settings.bot_trailing_distance_percent,
        "timezone": settings.bot_timezone,
    }


# Only account-facing events cross the API boundary. Worker messages and data
# stay available in the database for operations and research.
ACCOUNT_ACTIVITY = {
    "bot_started": "Automated trading started.",
    "bot_stop": "Stop requested.",
    "bot_stopped": "Automated trading stopped.",
    "order_placed": "Entry order submitted.",
    "trade_opened": "Position opened.",
    "trade_closing": "Position close requested.",
    "trade_closed": "Position closed.",
    "no_balance": "Check the available balance on your exchange account.",
    "telegram_linked": "Telegram alerts connected.",
    "telegram_unlinked": "Telegram alerts disconnected.",
}


REVIEW_MS = 4 * 60 * 60_000  # the 4h strategies review the market once per closed 4h candle


def _activity(db: Session, user_id: int, venue, event_venue, now: datetime) -> dict:
    """What the client sees of the bot at work: recent market reviews (when, how many markets,
    how many new trades) and when the next one is due. No strategy names, rules or signals."""
    rows = db.execute(select(BotEvent.message, BotEvent.data).where(
        BotEvent.kind == "trend_scan", event_venue == venue, BotEvent.created_at >= now - timedelta(days=2))
        .order_by(BotEvent.id.desc()).limit(80)).all()
    markets = {}
    for message, data in rows:
        start = (data or {}).get("candle_start")
        if start is None:
            continue
        found = (data or {}).get("markets")
        if found is None:
            match = re.search(r"(\d+) coins read", message or "")
            found = int(match.group(1)) if match else 0
        at = int(start) + int((data or {}).get("candle_ms") or REVIEW_MS)  # 4h scans, and 1h scans since 8 Dec
        markets[at] = max(markets.get(at, 0), found)
    latest = sorted(markets, reverse=True)[:6]
    opened = []
    if latest:
        since = datetime.fromtimestamp(latest[-1] / 1000, timezone.utc)
        opened = [t if t.tzinfo else t.replace(tzinfo=timezone.utc) for t in db.scalars(select(BotTrade.opened_at).where(
            *trade_scope(user_id, venue), BotTrade.opened_at >= since,
            BotTrade.signal["strategy"].as_string().in_(trend.FOUR_HOUR_STRATEGIES))).all()]
    reviews = []
    for ms in latest:
        at = datetime.fromtimestamp(ms / 1000, timezone.utc)
        reviews.append({"at": at, "markets": markets[ms],
                        "new_trades": sum(1 for t in opened if at <= t < at + timedelta(minutes=35))})
    now_ms = int(now.timestamp() * 1000)
    every = trend.HOUR_MS if settings.bot_hourly_enabled else REVIEW_MS
    return {"reviews": reviews,
            "next_review_at": datetime.fromtimestamp((now_ms // every + 1) * every / 1000, timezone.utc)}


@router.get("/bot")
def bot_status(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    bot = _bot(db, user)
    db.commit()
    venue = connected_name(db, user)
    today = daily_stats(db, user.id, exchange_name=venue)
    open_trades = db.scalars(select(BotTrade).where(*trade_scope(user.id, venue), BotTrade.status.in_(ACTIVE))
                             .order_by(BotTrade.opened_at)).all()
    event_venue = func.coalesce(BotEvent.data["exchange_name"].as_string(), "Bybit")
    activity = select(BotEvent.id, BotEvent.kind, BotEvent.created_at).where(
        BotEvent.user_id == user.id, BotEvent.kind.in_(ACCOUNT_ACTIVITY))
    if venue:
        activity = activity.where(or_(event_venue == venue, BotEvent.kind.in_(("telegram_linked", "telegram_unlinked"))))
    events = db.execute(activity.order_by(BotEvent.id.desc()).limit(25)).all()
    link = db.scalar(select(TelegramLink).where(TelegramLink.user_id == user.id))
    # The main scan, the worker heartbeat (main strategy off) and the 4h scans all show the worker is alive.
    updated = db.scalar(select(BotEvent.created_at).where(BotEvent.kind.in_(("scan", "heartbeat", "trend_scan")),
                                                          event_venue == venue).order_by(BotEvent.id.desc()).limit(1))
    network = CLIENTS[venue]._site() if venue else bybit._site()
    return {
        "last_scan_at": updated,
        "activity": _activity(db, user.id, venue, event_venue, datetime.now(timezone.utc)),
        "status": bot.status,
        "close_positions": bot.close_positions,
        "started_at": bot.started_at,
        "last_error": "Your bot needs attention. Check your exchange connection and available balance." if bot.last_error else None,
        "network": network,
        "live_allowed": network != "main site" or settings.bot_live_trading,
        "rules": {"margin_mode": settings.bot_margin_mode, "max_hold_minutes": settings.bot_max_hold_minutes},
        "today": today,
        "open_trades": [_trade(t) for t in open_trades],
        "events": [{"id": e.id, "kind": e.kind, "level": "warning" if e.kind == "no_balance" else "info", "message": ACCOUNT_ACTIVITY[e.kind], "created_at": e.created_at} for e in events],
        "telegram": {
            "configured": telegram.configured(),
            "linked": bool(link and link.chat_id),
            "username": link.telegram_username if link else None,
        },
    }


@router.post("/bot/start")
def start_bot(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    db.scalar(select(User.id).where(User.id == user.id).with_for_update())
    connection = db.scalar(select(ExchangeConnection).where(ExchangeConnection.user_id == user.id))
    if connection is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Connect an exchange before starting the bot.")
    if subscriptions.active(db, user.id) is None:
        ended = subscriptions.current(db, user.id) is not None
        raise HTTPException(status.HTTP_403_FORBIDDEN, subscriptions.PLAN_ENDED if ended else subscriptions.NO_PLAN)
    try:
        own_key = decrypt(connection.api_key_encrypted)
    except KeyStoreError:
        own_key = None
    if own_key and connection.account_uid is None:  # connected before the UID was saved: look it up once
        try:
            connection.account_uid = CLIENTS[connection.exchange_name].account_uid(
                own_key, decrypt(connection.api_secret_encrypted))
        except (ExchangeError, KeyStoreError):
            pass
    shared = key_guard.other_connection(db, connection.exchange_name, own_key, user.id, connection.account_uid)
    if shared is not None and shared.id < connection.id:  # the account that connected the key first keeps it
        raise HTTPException(status.HTTP_409_CONFLICT, key_guard.KEY_SHARED)
    client = CLIENTS[connection.exchange_name]
    if client._site() == "main site" and not settings.bot_live_trading:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Live trading is unavailable. Connect a Demo Trading account.")
    bot = _bot(db, user)
    if bot.status == "running":
        return {"status": bot.status}
    try:
        key, secret = decrypt(connection.api_key_encrypted), decrypt(connection.api_secret_encrypted)
        client.ensure_margin_mode(key, secret)
    except KeyStoreError:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR,
                            "The saved key cannot be read on this server. Disconnect and connect the exchange again.") from None
    except ExchangeError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Could not prepare the account: {error.message}") from None
    try:
        equity, _ = client.trading_balance(key, secret)
    except ExchangeError:
        equity = None
    now = datetime.now(timezone.utc)
    bot.status, bot.close_positions, bot.started_at, bot.last_error = "running", False, now, None
    if equity is not None and equity <= 0:
        bot.last_error = ("The Unified Trading balance is 0, so the bot cannot open trades. "
                          "Check the balance on the connected futures account.")
        bot.last_error_at = now
    bot.last_summary_date = datetime.now(ZoneInfo(settings.bot_timezone)).date().isoformat()
    db.add(BotEvent(user_id=user.id, kind="bot_started", level="info",
                    message=f"Bot started on {connection.exchange_name} {client._site()} ({settings.bot_margin_mode} margin).", data={**_rules(), "exchange_name": connection.exchange_name}))
    db.commit()
    return {"status": bot.status}


class StopRequest(BaseModel):
    close_positions: bool = False


@router.post("/bot/stop")
def stop_bot(data: StopRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Stop opening trades. Open positions either close now (close_positions) or
    finish by take-profit, stop-loss or the time limit; then the bot is stopped."""
    bot = _bot(db, user)
    active = db.scalar(select(func.count()).select_from(BotTrade)
                       .where(BotTrade.user_id == user.id, BotTrade.status.in_(("pending",) + ACTIVE))) or 0
    if active == 0:
        bot.status, bot.stopped_at = "stopped", datetime.now(timezone.utc)
        message = "Bot stopped."
    else:
        bot.status, bot.close_positions = "stopping", data.close_positions or bot.close_positions
        message = (f"Bot stopping: closing {active} open position(s) now." if bot.close_positions
                   else f"Bot stopping: no new trades; {active} open position(s) will finish by TP, SL or the time limit.")
    db.add(BotEvent(user_id=user.id, kind="bot_stop", level="info", message=message,
                    data={"exchange_name": connected_name(db, user)}))
    db.commit()
    return {"status": bot.status}


@router.get("/trades")
def trade_history(limit: int = Query(default=200, ge=1, le=1000),
                  user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    venue = connected_name(db, user)
    trades = db.scalars(select(BotTrade).where(*trade_scope(user.id, venue))
                        .order_by(BotTrade.opened_at.desc()).limit(limit)).all()
    return [_trade(t) for t in trades]


@router.get('/trades/daily')
def daily_trade_history(day: date | None = None, limit: int = Query(default=100, ge=1, le=200),
                        offset: int = Query(default=0, ge=0),
                        user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    today = _today_start().date()
    selected = day or today
    if selected > today:
        raise HTTPException(400, 'Choose today or an earlier UTC date.')
    start, end = day_bounds(selected)
    venue = connected_name(db, user)
    stats = daily_stats(db, user.id, selected, venue)
    closed = db.scalars(select(BotTrade).where(*trade_scope(user.id, venue),
        BotTrade.status == 'closed', BotTrade.closed_at >= start, BotTrade.closed_at < end)
        .order_by(BotTrade.closed_at.desc(), BotTrade.id.desc()).offset(offset).limit(limit)).all()
    opened = db.scalars(select(BotTrade).where(*trade_scope(user.id, venue),
        BotTrade.status.in_(ACTIVE)).order_by(BotTrade.opened_at)).all()
    return dict(today=today.isoformat(), timezone='UTC', stats=stats,
                open_trades=[_trade(t) for t in opened],
                trades=_closed_rows(db, user.id, venue, start, end, closed, offset),
                days=history_days(db, user.id, today, venue), offset=offset, limit=limit,
                has_more=offset+len(closed)<stats['closed']-stats['half_closes'])


@router.get('/trades/report')
def trade_report(period: str = 'today', date_from: date | None = None, date_to: date | None = None,
                 limit: int = Query(default=25, ge=1, le=200), offset: int = Query(default=0, ge=0),
                 user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    today = _today_start().date()
    try:
        start, end = report_bounds(period, today, date_from, date_to)
    except ValueError as error:
        raise HTTPException(400, str(error)) from None
    venue = connected_name(db, user)
    stats = period_stats(db, user.id, start, end, venue)
    closed = db.scalars(select(BotTrade).where(*trade_scope(user.id, venue),
        BotTrade.status == 'closed', BotTrade.closed_at >= start, BotTrade.closed_at < end)
        .order_by(BotTrade.closed_at.desc(), BotTrade.id.desc()).offset(offset).limit(limit)).all()
    opened = db.scalars(select(BotTrade).where(*trade_scope(user.id, venue),
        BotTrade.status.in_(ACTIVE)).order_by(BotTrade.opened_at)).all()
    return dict(today=today.isoformat(), timezone='UTC', period=period, stats=stats,
                open_trades=[_trade(t) for t in opened],
                trades=_closed_rows(db, user.id, venue, start, end, closed, offset),
                offset=offset, limit=limit, has_more=offset+len(closed)<stats['closed']-stats['half_closes'])


@router.post("/telegram/link")
def telegram_link(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """A one-time t.me link. Opening it and pressing Start links that chat."""
    if not telegram.configured():
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Telegram alerts are not set up on the server yet (TELEGRAM_BOT_TOKEN is empty).")
    try:
        username = telegram.bot_username()
    except telegram.TelegramError as error:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(error)) from None
    link = db.scalar(select(TelegramLink).where(TelegramLink.user_id == user.id))
    if link is None:
        link = TelegramLink(user_id=user.id)
        db.add(link)
    link.link_code = secrets.token_urlsafe(18)
    link.code_expires_at = datetime.now(timezone.utc) + timedelta(minutes=15)
    db.commit()
    return {"url": f"https://t.me/{username}?start={link.link_code}", "expires_in_minutes": 15}


@router.delete("/telegram", status_code=status.HTTP_204_NO_CONTENT)
def telegram_unlink(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    db.execute(delete(TelegramLink).where(TelegramLink.user_id == user.id))
    db.add(BotEvent(user_id=user.id, kind="telegram_unlinked", level="info", message="Telegram alerts turned off."))
    db.commit()


@lru_cache(maxsize=64)
def _closed_candles(symbol: str, interval: str, end_ms: int, venue="Bybit"):
    candles = CLIENTS[venue].chart_candles(symbol, interval, end_ms)
    if not candles:
        raise ExchangeError("Closed chart candles are not available yet.")
    return candles


@router.get("/bot/position-chart")
def position_chart(interval: str = Query("15", pattern="^(1|5|15|60|240)$"),
                   user: User = Depends(get_current_user), db: Session = Depends(get_db),
                   known_snapshot: str | None = None):
    venue = connected_name(db, user)
    base = select(BotTrade).where(*trade_scope(user.id, venue))
    trade = db.scalar(base.where(BotTrade.status.in_(ACTIVE)).order_by(
        BotTrade.opened_at.desc(), BotTrade.id.desc()).limit(1))
    if trade is None:
        trade = db.scalar(base.where(BotTrade.status == "closed").order_by(
            BotTrade.closed_at.desc(), BotTrade.id.desc()).limit(1))
    if trade is None:
        if not venue:
            return {"trade": None}
        try:
            candles = CLIENTS[venue].chart_candles("BTCUSDT", interval, None)
        except ExchangeError as error:
            raise HTTPException(502, error.message) from None
        return {"trade": None, "exchange_name": venue, "symbol": "BTCUSDT", "candles": candles}
    client = CLIENTS[trade.exchange_name]
    closed = trade.status == "closed"
    snapshot = None
    try:
        if closed and trade.closed_at:
            end = trade.closed_at
            end_ms = int((end if end.tzinfo else end.replace(tzinfo=timezone.utc)).timestamp() * 1000)
            snapshot = f"{trade.id}/{interval}/{end_ms}"
            if snapshot == known_snapshot:
                return {"trade": _trade(trade), "snapshot": snapshot}
            candles = _closed_candles(trade.symbol, interval, end_ms, trade.exchange_name)
        else:
            candles = client.chart_candles(trade.symbol, interval, None)
    except ExchangeError as error:
        raise HTTPException(502, error.message) from None
    trigger = None
    if not closed and (trade.signal or {}).get("trailing"):
        connection = db.scalar(select(ExchangeConnection).where(
            ExchangeConnection.user_id == user.id, ExchangeConnection.exchange_name == trade.exchange_name))
        if connection:
            try:
                trigger = client.chart_trigger(decrypt(connection.api_key_encrypted),
                                              decrypt(connection.api_secret_encrypted), trade)
            except (ExchangeError, KeyStoreError):
                pass  # Show the saved activation separately if the exchange trigger is unavailable.
    return {"trade": _trade(trade), "trigger": trigger, "candles": candles, "snapshot": snapshot}
