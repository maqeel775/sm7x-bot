"""Bot routes: status, start, stop, trade history, and linking Telegram.

The trading itself runs in the worker (python -m app.bot); these routes only
change what the worker should do and report what it has done.
"""

import secrets
from functools import lru_cache
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.bot import telegram
from app.bot.statistics import day_bounds, daily_stats, history_days, period_stats, report_bounds
from app.config import settings
from app.crypto import KeyStoreError, decrypt
from app.database import get_db
from app.deps import get_current_user
from app.exchanges import ExchangeError, bybit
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


def _today_start() -> datetime:
    return day_bounds()[0]


def _trade(t: BotTrade) -> dict:
    settlement = (t.signal or {}).get("settlement") or {}
    return {
        "id": t.id, "symbol": t.symbol, "side": t.side, "qty": t.qty, "leverage": t.leverage, "margin": t.margin,
        "entry_price": t.entry_price, "exit_price": t.exit_price, "take_profit": None if (t.signal or {}).get("floating_tp") else t.take_profit,
        "profit_milestone": t.take_profit, "floating_tp": bool((t.signal or {}).get("floating_tp")), "stop_loss": t.stop_loss,
        "trailing": (t.signal or {}).get("trailing"),
        "risk": (t.signal or {}).get("risk"),
        "settlement_wait": settlement.get("waiting_for"), "pnl_before_funding": settlement.get("before_funding"),
        "pnl": t.pnl, "status": t.status, "exit_reason": t.exit_reason, "network": t.network,
        "opened_at": t.opened_at, "closed_at": t.closed_at,
    }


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


@router.get("/bot")
def bot_status(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    bot = _bot(db, user)
    db.commit()
    today = daily_stats(db, user.id)
    open_trades = db.scalars(select(BotTrade).where(BotTrade.user_id == user.id, BotTrade.status.in_(ACTIVE))
                             .order_by(BotTrade.opened_at)).all()
    events = db.scalars(select(BotEvent).where(BotEvent.user_id == user.id)
                        .order_by(BotEvent.id.desc()).limit(25)).all()
    link = db.scalar(select(TelegramLink).where(TelegramLink.user_id == user.id))
    last_scan = db.scalar(select(BotEvent).where(BotEvent.kind == "scan").order_by(BotEvent.id.desc()).limit(1))
    network = bybit._site()
    return {
        "last_scan_at": last_scan.created_at if last_scan else None,
        "last_scan": {
            "at": last_scan.created_at,
            "message": last_scan.message,
            "signals": [f"{s['symbol']} {'long' if s['side'] == 'Buy' else 'short'}" for s in (last_scan.data or {}).get("signals", [])],
        } if last_scan else None,
        "status": bot.status,
        "close_positions": bot.close_positions,
        "started_at": bot.started_at,
        "last_error": bot.last_error,
        "network": network,
        "live_allowed": network != "main site" or settings.bot_live_trading,
        "rules": _rules(),
        "today": {**today, "target": settings.bot_min_trades_per_day},
        "open_trades": [_trade(t) for t in open_trades],
        "events": [{"id": e.id, "kind": e.kind, "level": e.level, "message": e.message, "created_at": e.created_at} for e in events],
        "telegram": {
            "configured": telegram.configured(),
            "linked": bool(link and link.chat_id),
            "username": link.telegram_username if link else None,
        },
    }


@router.post("/bot/start")
def start_bot(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    connection = db.scalar(select(ExchangeConnection).where(ExchangeConnection.user_id == user.id))
    if connection is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Connect an exchange before starting the bot.")
    if bybit._site() == "main site" and not settings.bot_live_trading:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Live trading is switched off. The bot runs on Bybit testnet until BOT_LIVE_TRADING=true is set on the server.")
    bot = _bot(db, user)
    if bot.status == "running":
        return {"status": bot.status}
    try:
        key, secret = decrypt(connection.api_key_encrypted), decrypt(connection.api_secret_encrypted)
        bybit.ensure_margin_mode(key, secret)
    except KeyStoreError:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR,
                            "The saved key cannot be read on this server. Disconnect and connect the exchange again.") from None
    except ExchangeError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Could not prepare the account: {error.message}") from None
    try:
        equity, _ = bybit.trading_balance(key, secret)
    except ExchangeError:
        equity = None
    now = datetime.now(timezone.utc)
    bot.status, bot.close_positions, bot.started_at, bot.last_error = "running", False, now, None
    if equity is not None and equity <= 0:
        bot.last_error = ("The Unified Trading balance is 0, so the bot cannot open trades. "
                          "Move funds from Funding to Unified Trading on Bybit.")
        bot.last_error_at = now
    bot.last_summary_date = datetime.now(ZoneInfo(settings.bot_timezone)).date().isoformat()
    db.add(BotEvent(user_id=user.id, kind="bot_started", level="info",
                    message=f"Bot started on Bybit {bybit._site()} ({settings.bot_margin_mode} margin).", data=_rules()))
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
    db.add(BotEvent(user_id=user.id, kind="bot_stop", level="info", message=message))
    db.commit()
    return {"status": bot.status}


class BacktestRequest(BaseModel):
    days: int = 7
    pairs: int = 20
    balance: float = 5000.0
    fee_percent: float = 0.055  # Bybit taker fee per side, regular account
    base_minutes: int = 1  # candle size loaded from Bybit; 5 allows longer periods
    variants: list[dict] | None = None  # see backtest.Variant


@router.post("/bot/backtest")
def backtest(data: BacktestRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Replay real Bybit history (main site, public data) to compare strategies. Takes up to a minute."""
    from app.bot import backtest as engine  # imported here: only needed for this route

    days, pairs = max(1, min(data.days, 60)), max(3, min(data.pairs, 50))
    base = data.base_minutes if data.base_minutes in (1, 5, 15) else 1
    try:
        report = engine.run(days=days, pairs=pairs, balance=data.balance, fee_percent=data.fee_percent,
                            variants=data.variants, base_minutes=base)
    except (RuntimeError, TypeError) as error:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(error)) from None
    db.add(BotEvent(user_id=user.id, kind="backtest", level="info",
                    message=f"Backtest: {days} days, {len(report['pairs'])} pairs.", data=report))
    db.commit()
    return report


@router.get("/trades")
def trade_history(limit: int = Query(default=200, ge=1, le=1000),
                  user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    trades = db.scalars(select(BotTrade).where(BotTrade.user_id == user.id)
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
    stats = daily_stats(db, user.id, selected)
    closed = db.scalars(select(BotTrade).where(BotTrade.user_id == user.id,
        BotTrade.status == 'closed', BotTrade.closed_at >= start, BotTrade.closed_at < end)
        .order_by(BotTrade.closed_at.desc(), BotTrade.id.desc()).offset(offset).limit(limit)).all()
    opened = db.scalars(select(BotTrade).where(BotTrade.user_id == user.id,
        BotTrade.status.in_(ACTIVE)).order_by(BotTrade.opened_at)).all()
    return dict(today=today.isoformat(), timezone='UTC', stats=stats,
                open_trades=[_trade(t) for t in opened], trades=[_trade(t) for t in closed],
                days=history_days(db, user.id, today), offset=offset, limit=limit,
                has_more=offset+len(closed)<stats['closed'])


@router.get('/trades/report')
def trade_report(period: str = 'today', date_from: date | None = None, date_to: date | None = None,
                 limit: int = Query(default=25, ge=1, le=200), offset: int = Query(default=0, ge=0),
                 user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    today = _today_start().date()
    try:
        start, end = report_bounds(period, today, date_from, date_to)
    except ValueError as error:
        raise HTTPException(400, str(error)) from None
    stats = period_stats(db, user.id, start, end)
    closed = db.scalars(select(BotTrade).where(BotTrade.user_id == user.id,
        BotTrade.status == 'closed', BotTrade.closed_at >= start, BotTrade.closed_at < end)
        .order_by(BotTrade.closed_at.desc(), BotTrade.id.desc()).offset(offset).limit(limit)).all()
    opened = db.scalars(select(BotTrade).where(BotTrade.user_id == user.id,
        BotTrade.status.in_(ACTIVE)).order_by(BotTrade.opened_at)).all()
    return dict(today=today.isoformat(), timezone='UTC', period=period, stats=stats,
                open_trades=[_trade(t) for t in opened], trades=[_trade(t) for t in closed],
                offset=offset, limit=limit, has_more=offset+len(closed)<stats['closed'])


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
def _closed_candles(symbol: str, interval: str, end_ms: int):
    candles = bybit.chart_candles(symbol, interval, end_ms)
    if not candles:
        raise ExchangeError("Closed chart candles are not available yet.")
    return candles


@router.get("/bot/position-chart")
def position_chart(interval: str = Query("15", pattern="^(1|5|15|60|240)$"),
                   user: User = Depends(get_current_user), db: Session = Depends(get_db),
                   known_snapshot: str | None = None):
    base = select(BotTrade).where(BotTrade.user_id == user.id)
    trade = db.scalar(base.where(BotTrade.status.in_(ACTIVE)).order_by(
        BotTrade.opened_at.desc(), BotTrade.id.desc()).limit(1))
    if trade is None:
        trade = db.scalar(base.where(BotTrade.status == "closed").order_by(
            BotTrade.closed_at.desc(), BotTrade.id.desc()).limit(1))
    if trade is None:
        return {"trade": None}
    closed = trade.status == "closed"
    snapshot = None
    try:
        if closed and trade.closed_at:
            end = trade.closed_at
            end_ms = int((end if end.tzinfo else end.replace(tzinfo=timezone.utc)).timestamp() * 1000)
            snapshot = f"{trade.id}/{interval}/{end_ms}"
            if snapshot == known_snapshot:
                return {"trade": _trade(trade), "snapshot": snapshot}
            candles = _closed_candles(trade.symbol, interval, end_ms)
        else:
            candles = bybit.chart_candles(trade.symbol, interval, None)
    except ExchangeError as error:
        raise HTTPException(502, error.message) from None
    trigger = None
    if not closed and (trade.signal or {}).get("trailing"):
        connection = db.scalar(select(ExchangeConnection).where(
            ExchangeConnection.user_id == user.id, ExchangeConnection.exchange_name == trade.exchange_name))
        if connection:
            try:
                trigger = bybit.chart_trigger(decrypt(connection.api_key_encrypted),
                                              decrypt(connection.api_secret_encrypted), trade)
            except (ExchangeError, KeyStoreError):
                pass  # Show the saved activation separately if the exchange trigger is unavailable.
    return {"trade": _trade(trade), "trigger": trigger, "candles": candles, "snapshot": snapshot}
