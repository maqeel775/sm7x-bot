"""The bot worker: scans the market, opens and manages positions, sends Telegram alerts.

Every few seconds (BOT_POLL_SECONDS) it:
  1. reads Telegram messages, to link users who opened their link
  2. manages every running bot's open trades: records the ones Bybit closed by
     take-profit or stop-loss, and closes those past the time limit
  3. after each signal candle closes (BOT_CANDLE_MINUTES, default 1 minute), scans
     the top pairs once (shared by all users) and lets each running bot open trades
     on the signals, up to its free slots
  4. sends a daily summary after midnight (BOT_TIMEZONE)

Take-profit and stop-loss sit on Bybit with each order, so they work even if this
worker is offline. The time limit needs the worker running.
"""

import json
import logging
import math
import re
import secrets
import time
from collections import Counter
from threading import Lock
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from app import subscriptions
from app.bot import exit_depth, exit_reasons
from app.bot import donchian, thrust, statistics, strategy, telegram, risk_exits, trend
from app.bot.strategy import Candle, Rules
from app.config import settings
from app.crypto import KeyStoreError, decrypt
from app.database import SessionLocal
from app.exchanges import ExchangeError, bybit
from app.models import Bot, BotEvent, BotTrade, ExchangeConnection, TelegramLink, User

log = logging.getLogger("sm7x.bot")

GRACE_MS = 3_000  # wait this long after a candle closes before reading it
HOUR_MS = 60 * 60_000
REFRESH_SECONDS = 6 * 60 * 60  # how often the pair list and trading rules are reloaded
RECOVERED_AFTER = timedelta(minutes=5)
DEFER_RETRY_SECONDS = 15  # how often 4h entries waiting on a BingX stop confirmation are retried  # a bot error older than this clears once positions read fine
STOP_LOOKUP_GRACE = 300  # seconds a BingX stop we sent may stay invisible before we send another
CLOSE_CHECKS = 6  # cycles to wait for Bybit's closed-PnL record before giving up on the figure
ACTIVE = ("open", "closing")
# A resting limit entry is tracked too: it holds a slot and its symbol until it fills or expires.
TRACKED = ("pending",) + ACTIVE


class FourHour:
    """A strategy run by the 4h machinery: its signal module, label and own slot setting."""

    def __init__(self, module, label, enabled, max_positions, strategy=None, pool="4h"):
        self.module, self.label = module, label
        self.strategy = strategy or module.STRATEGY
        self.pool = pool  # specs of one pool share a scan and an against-BTC allowance
        self._enabled, self._max = enabled, max_positions

    @property
    def enabled(self) -> bool:
        return getattr(settings, self._enabled)

    @property
    def max_positions(self) -> int:
        return getattr(settings, self._max)


TREND = FourHour(trend, "Trend", "bot_trend_enabled", "bot_trend_max_positions")
DONCHIAN = FourHour(donchian, "Breakout", "bot_donchian_enabled", "bot_donchian_max_positions")
FOUR_HOUR = (TREND, DONCHIAN)  # entries in this order: trend first when both want a coin
# 8 Dec 2026, owner's choice: the same two rules on closed 1h candles, 1 + 1 slots of their own.
# Backtest (80 coins, Jun 2024-Dec 2026, 0.05% slippage): with the 4h pool, days without an entry
# 61 -> 6 of 920, about 12 entries a day, total 164R -> 541R, drawdown 22.6R -> 36.5R; at 0.10%
# slippage 347R with a 56R drawdown.
TREND_1H = FourHour(trend, "Trend 1h", "bot_hourly_enabled", "bot_hourly_trend_max_positions",
                    strategy=trend.STRATEGY_1H, pool="1h")
DONCHIAN_1H = FourHour(donchian, "Breakout 1h", "bot_hourly_enabled", "bot_hourly_donchian_max_positions",
                       strategy=donchian.STRATEGY_1H, pool="1h")
# 10 Dec 2026, owner's choice: a third 1h rule, momentum thrust (app/bot/thrust.py), one slot of its own,
# in the 1h pool (same exits, risk and BTC allowance). Backtest with Trend 4h off: 801R vs 607R, drawdown
# 43R vs 33R (0.10% slippage: 536R vs 402R, 60R vs 51R).
THRUST_1H = FourHour(thrust, "Momentum 1h", "bot_thrust_enabled", "bot_thrust_max_positions",
                     strategy=thrust.STRATEGY_1H, pool="1h")
HOURLY = (TREND_1H, DONCHIAN_1H, THRUST_1H)
ALL_SPECS = FOUR_HOUR + HOURLY


class Timeframe:
    """One pool's candles: interval, candle length, entry window and its strategies."""

    def __init__(self, name, interval, candle_ms, entry_window_ms, specs):
        self.name, self.interval, self.candle_ms = name, interval, candle_ms
        self.entry_window_ms, self.specs = entry_window_ms, specs

    @property
    def strategies(self) -> tuple:
        return tuple(s.strategy for s in self.specs)


FOUR_HOUR_TF = Timeframe("4h", trend.INTERVAL, trend.CANDLE_MS, trend.ENTRY_WINDOW_MS, FOUR_HOUR)
HOURLY_TF = Timeframe("1h", trend.HOUR_INTERVAL, trend.HOUR_MS, trend.HOURLY_ENTRY_WINDOW_MS, HOURLY)


def four_hour_label(trade) -> str:
    return next((s.label for s in ALL_SPECS if s.strategy == trend.strategy_of(trade)), TREND.label)


class CycleState:
    """Per pool: last candle handled, when to retry a failed scan, and entries waiting on a BingX stop."""

    def __init__(self):
        self.last_candle: int | None = None
        self.retry_after = 0.0
        self.deferred = None  # (candle, readings, [(strategy, bot id, symbols)])
        self.deferred_retry_after = 0.0


def _state_property(field):
    return property(lambda self: getattr(self.cycles["4h"], field),
                    lambda self, value: setattr(self.cycles["4h"], field, value))


FINISHED_ORDER = ("Filled", "Cancelled", "PartiallyFilledCanceled", "Rejected", "Deactivated")


def aware(moment: datetime | None) -> datetime | None:
    """Treat stored times without a zone as UTC."""
    if moment is not None and moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment


def record(db, user_id: int | None, kind: str, message: str, level: str = "info", **data) -> None:
    if isinstance(getattr(db, "info", None), dict) and "exchange_name" in db.info:
        data.setdefault("exchange_name", db.info["exchange_name"])
    db.add(BotEvent(user_id=user_id, kind=kind, level=level, message=message, data=data))


def entry_decision(db, user_id, kind, reason, message, signal, *, level="info", **details):
    data = dict(reason=reason, symbol=signal["symbol"], side=signal["side"],
                strategy=settings.bot_strategy, exit_policy=settings.bot_exit_policy, signal=signal)
    data.update(details)  # the trend strategy names itself here
    record(db, user_id, kind, message, level, **data)
    log.info("Entry decision %s %s", kind, json.dumps(data, separators=(",", ":")))


def against_allowance(market: dict | None) -> int:
    """Open trend/breakout positions allowed against BTC's side, per pool. 8 Dec, owner's choice: more
    while BTC stalls. Backtest (80 coins, Jun 2024-Dec 2026, 4h 4+4 + 1h 1+1, 0.10% slippage): max 2
    against while BTC made no new low/high in 24h gave 396R vs 369R, drawdown 34.6R vs 45.6R."""
    base = settings.bot_market_filter_against_max
    if market and market.get("stall"):
        return max(base, settings.bot_market_filter_stall_against_max)
    return base


def to_candles(rows: list[list[float]]) -> list[Candle]:
    return [Candle(int(r[0]), r[1], r[2], r[3], r[4], r[5]) for r in rows]


class Engine:
    # The 4h pool's state under its original names (tests and logs use them).
    last_trend_candle = _state_property("last_candle")
    trend_retry_after = _state_property("retry_after")
    deferred_entries = _state_property("deferred")
    deferred_retry_after = _state_property("deferred_retry_after")

    def __init__(self, client=bybit, tg=telegram, clock=time.time, session_factory=SessionLocal, venue_name="Bybit"):
        self.venue_name = venue_name
        self.client, self.tg, self.clock, self.session_factory = client, tg, clock, session_factory
        self.rules = Rules()
        self.instrument_rules: dict = {}
        self.universe: list[dict] = []
        self.refreshed_at = 0.0
        self.last_scanned_candle: int | None = None
        self.last_heartbeat_candle: int | None = None
        self.settlement_retry_after = 0.0
        self.telegram_offset = 0
        self.telegram_poll_after = 0.0
        self.telegram_poll_failures = 0
        self.telegram_problem: str | None = None
        # Pairs Bybit will not let this account trade (for example stock contracts that
        # need a signed agreement). Left out of scans until the worker restarts.
        self.blocked: set[str] = set()
        # (user, symbol) -> time (ms) until which a symbol is not retried for that account,
        # after the exchange rejected its entry order. Cleared when the worker restarts.
        self.rejected_until: dict[tuple[int, str], int] = {}
        # 1-hour candles change once an hour, so they are kept per pair until a new hour closes.
        self.hourly: dict[str, tuple[int, list[Candle]]] = {}
        # Trend machinery, per pool ("4h", "1h"): see CycleState.
        self.cycles = {"4h": CycleState(), "1h": CycleState()}

    # ---- time -------------------------------------------------------------------
    def site(self):
        return bybit._site() if self.venue_name == "Bybit" else self.client._site()

    def order_ref(self, trade):
        return trade.order_link_id if self.venue_name == "Bybit" else trade.order_id

    def now(self) -> datetime:
        return datetime.fromtimestamp(self.clock(), timezone.utc)

    def now_ms(self) -> int:
        return int(self.clock() * 1000)

    @staticmethod
    def candle_ms() -> int:
        return max(1, settings.bot_candle_minutes) * 60_000

    def closed_candle_start(self) -> int:
        """Start time of the signal candle that closed most recently."""
        length = self.candle_ms()
        return (self.now_ms() - GRACE_MS) // length * length - length

    # ---- main loop --------------------------------------------------------------
    def run_forever(self) -> None:
        log.info("SM7X bot worker started (%s %s, %s-minute candles, checks every %ss; main strategy %s, %s)",
                 self.venue_name, self.site(), settings.bot_candle_minutes, settings.bot_poll_seconds,
                 "on" if settings.main_enabled_on(self.venue_name) else "paused: no new entries",
                 ", ".join(f"{s.label.lower()} {'on' if s.enabled else 'off'}" for s in ALL_SPECS))
        while True:
            started = time.monotonic()
            try:
                self.cycle()
            except Exception:  # never let one bad cycle stop the worker
                log.exception("Bot cycle failed")
            time.sleep(max(1.0, settings.bot_poll_seconds - (time.monotonic() - started)))

    def cycle(self) -> None:
        with self.session_factory() as db:
            db.info["exchange_name"] = self.venue_name
            if self.venue_name == "Bybit":
                self.guard(db, None, self.poll_telegram, db)
            bots = db.scalars(select(Bot).join(ExchangeConnection, ExchangeConnection.user_id == Bot.user_id).where(
                ExchangeConnection.exchange_name == self.venue_name, Bot.status.in_(("running", "stopping")))).all()
            for bot in bots:
                if bot.status == "running":
                    self.guard(db, bot, self.end_if_plan_expired, db, bot)
            for bot in bots:
                if self.guard(db, bot, self.manage_checked, db, bot):
                    self.clear_recovered_error(db, bot)

            running = [bot for bot in bots if bot.status == "running"]
            candle = self.closed_candle_start()
            if not settings.main_enabled_on(self.venue_name) and bots and candle != self.last_heartbeat_candle:
                # With the main strategy off nothing else is recorded every candle; the dashboard's
                # "Last update" reads this so a healthy worker is not shown as delayed.
                self.last_heartbeat_candle = candle
                record(db, None, "heartbeat", f"{self.venue_name}: open positions checked.")
                db.commit()
            if settings.main_enabled_on(self.venue_name) and running and candle != self.last_scanned_candle:
                self.last_scanned_candle = candle
                signals = self.guard(db, None, self.scan, db, candle)
                if signals is not None:
                    for bot in running:
                        if bot.status == "running":
                            self.guard(db, bot, self.open_trades, db, bot, signals)
            if any(s.enabled for s in FOUR_HOUR):
                self.trend_cycle(db, bots)
            if any(s.enabled for s in HOURLY):
                self.trend_cycle(db, bots, HOURLY_TF)
            for bot in running:
                self.guard(db, bot, self.daily_summary, db, bot)

            if self.clock() >= self.settlement_retry_after:
                self.settlement_retry_after = self.clock() + 15
                self.guard(db, None, self.retry_settlement, db)

    def manage_checked(self, db, bot) -> bool:
        self.manage(db, bot)
        return True

    def clear_recovered_error(self, db, bot) -> None:
        """Clear a bot error that has not repeated for RECOVERED_AFTER while its positions are read fine.
        A persistent problem keeps refreshing last_error_at, so it stays on the dashboard."""
        at = getattr(bot, "last_error_at", None)
        if not getattr(bot, "last_error", None) or at is None:
            return
        at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
        if self.now() - at >= RECOVERED_AFTER:
            bot.last_error = None
            db.commit()

    def retry_settlement(self, db):
        needs_settlement = BotTrade.pnl.is_(None)
        if self.venue_name == "Bybit":
            needs_settlement |= BotTrade.signal["settlement"]["funding_estimated"].as_boolean().is_(True)
        pending = select(BotTrade).join(ExchangeConnection, ExchangeConnection.user_id == BotTrade.user_id).where(
            BotTrade.exchange_name == self.venue_name, BotTrade.status == "closed", needs_settlement, BotTrade.network == self.site(),
            ExchangeConnection.exchange_name == BotTrade.exchange_name)
        due = func.coalesce(BotTrade.signal["settlement"]["next_retry_at"].as_integer(), 0)
        trade = db.scalar(pending.where(due <= int(self.clock())).order_by(due, BotTrade.id)
                          .limit(1).with_for_update(skip_locked=True, of=BotTrade))
        if trade is None:
            return
        try:
            _, key, secret = self.keys(db, trade.user_id)
        except (ExchangeError, KeyStoreError):
            self.defer_settlement(trade, "connection")
            return
        previous_pnl = trade.pnl
        if self.settle(trade, key, secret):
            estimated = trade.signal["settlement"].get("funding_estimated")
            if estimated and previous_pnl == trade.pnl:
                return
            record(db, trade.user_id, "trade_reconciled",
                   f"Confirmed {trade.symbol} close on {self.venue_name}"
                   + (f" (funding {trade.signal['settlement']['funding']:+.2f} USDT estimated from public rates: "
                      f"the account ledger had no record)." if estimated else "."),
                   trade_id=trade.id, pnl=trade.pnl, exit_price=trade.exit_price, funding_estimated=bool(estimated))

    def guard(self, db, bot: Bot | None, step, *args):
        """Run one step; record any failure against the bot and carry on."""
        try:
            result = step(*args)
            db.commit()
            return result
        except (ExchangeError, KeyStoreError, telegram.TelegramError) as error:
            db.rollback()
            message = getattr(error, "message", None) or str(error)
            level = "error"
        except Exception as error:  # a bug: log the details, keep running
            db.rollback()
            log.exception("Bot step %s failed", step.__name__)
            message, level = f"Unexpected error in {step.__name__}: {error}", "error"
        user_id = bot.user_id if bot else None
        if bot is not None:
            bot = db.get(Bot, bot.id)
            if bot.last_error != message:
                record(db, user_id, "error", message, level)
            bot.last_error, bot.last_error_at = message, self.now()
        else:
            record(db, None, "error", message, level)
        db.commit()
        return None

    # ---- keys -------------------------------------------------------------------
    def keys(self, db, user_id: int) -> tuple[ExchangeConnection, str, str]:
        connection = db.scalar(select(ExchangeConnection).where(ExchangeConnection.user_id == user_id,
            ExchangeConnection.exchange_name == self.venue_name))
        if connection is None:
            raise ExchangeError("No exchange is connected, so the bot cannot trade.")
        return connection, decrypt(connection.api_key_encrypted), decrypt(connection.api_secret_encrypted)

    # ---- scanning ---------------------------------------------------------------
    def refresh_market(self, db) -> None:
        if self.universe and self.clock() - self.refreshed_at < REFRESH_SECONDS:
            return
        self.instrument_rules = self.client.instruments()
        self.universe = self.client.top_symbols(settings.bot_universe_size, self.instrument_rules)
        self.refreshed_at = self.clock()
        self.universe = [row for row in self.universe if row["symbol"] not in self.blocked]
        record(db, None, "universe", f"Watching the top {len(self.universe)} USDT perpetuals by 24h volume.",
               symbols=[row["symbol"] for row in self.universe])

    def scan(self, db, candle: int) -> list[strategy.Signal]:
        """Signals on the candle that just closed, strongest (most traded) first."""
        self.refresh_market(db)
        now_ms = self.now_ms()
        interval = str(max(1, settings.bot_candle_minutes))
        last_hour = (now_ms - GRACE_MS) // HOUR_MS * HOUR_MS - HOUR_MS

        if settings.bot_strategy == "perp_spot_reference":
            if self.site() == "main site":
                raise ExchangeError("Spot-reference strategy runs on testnet or demo trading only.")
            spot, perps = self.client.quote_maps()
            signals = []
            candle_errors = {}
            skipped_candidates = []
            matched = 0
            for row in self.universe:
                symbol = row["symbol"]
                if symbol not in spot or symbol not in perps or symbol in self.blocked:
                    continue
                matched += 1
                side = strategy.spot_reference_side(spot[symbol], perps[symbol])
                if not side:
                    continue
                candidate = dict(symbol=symbol, side=side, spot_bid=spot[symbol][0], spot_ask=spot[symbol][1],
                                 perp_bid=perps[symbol][0], perp_ask=perps[symbol][1])
                if row["turnover"] < settings.bot_min_turnover_usdt:
                    # Coins under ~5M USDT a day lost the most on Demo (avg -0.22R, 20-25 Nov).
                    skipped_candidates.append(dict(candidate, reason="low_volume", turnover=row["turnover"],
                                                   min_turnover=settings.bot_min_turnover_usdt))
                    continue
                gap = strategy.reference_gap_percent(side, spot[symbol], perps[symbol])
                if 0 < settings.bot_max_reference_gap_percent < gap:
                    # A large perp-spot gap tends to persist instead of closing (Demo, 20-25 Nov).
                    skipped_candidates.append(dict(candidate, reason="reference_gap_too_wide", gap_percent=round(gap, 3),
                                                   max_gap_percent=settings.bot_max_reference_gap_percent))
                    continue
                if self.venue_name == "BingX":
                    reason = strategy.bingx_reference_issue(spot[symbol], perps[symbol])
                    if reason:
                        skipped_candidates.append(dict(candidate, reason=reason))
                        continue
                try:
                    bars = to_candles(self.client.candles(symbol, interval, 80, now_ms))
                except (ExchangeError, ValueError, TypeError, IndexError) as error:
                    skipped_candidates.append(dict(candidate, reason="candle_request_failed"))
                    candle_errors[symbol] = str(error)
                    log.warning("Skipping candles for %s: %s", symbol, error)
                    continue
                if len(bars) < 20 or bars[-1].start != candle:
                    skipped_candidates.append(dict(candidate, reason="insufficient_candles" if len(bars) < 20 else "stale_candle",
                                                   bars=len(bars), latest_candle=bars[-1].start if bars else None))
                    continue
                closes = [b.close for b in bars]
                move = strategy.atr([b.high for b in bars], [b.low for b in bars], closes, 14)
                if not move:
                    skipped_candidates.append(dict(candidate, reason="atr_unavailable"))
                    continue
                entry = perps[symbol][0 if side == "Buy" else 1]
                anchor = (min(b.low for b in bars[-5:]) - .1*move if side == "Buy"
                          else max(b.high for b in bars[-5:]) + .1*move)
                reference = spot[symbol][0 if side == "Buy" else 1]
                signals.append(strategy.Signal(symbol,side,entry,move,strategy.rsi(closes,14),
                                               reference,row["turnover"],candle,anchor,reference))
            message = (f"Scanned {len(self.universe)} perpetuals; {matched} with spot reference; "
                       f"{len(signals)} price-gap candidates before risk checks.")
            if candle_errors:
                message += f" Candle data unavailable for {', '.join(candle_errors)}."
            record(db, None, "scan", message, "warning" if candle_errors else "info",
                   exchange_name=self.venue_name, candle_start=candle, candle_errors=candle_errors, skipped_candidates=skipped_candidates, signals=[s.to_dict() for s in signals])
            log.info("%s",message)
            return signals

        request_lock = Lock()
        next_request = 0.0

        def candles(symbol: str, timeframe: str):
            nonlocal next_request
            for attempt in range(3):
                with request_lock:
                    time.sleep(max(0, next_request - time.monotonic()))
                    next_request = time.monotonic() + 0.15
                try:
                    return to_candles(self.client.candles(symbol, timeframe, 80, now_ms))
                except ExchangeError as error:
                    if error.code != 10006 or attempt == 2:
                        raise
                    with request_lock:
                        next_request = max(next_request, time.monotonic() + 2 ** attempt)

        def check(row: dict):
            symbol = row["symbol"]
            try:
                recent = candles(symbol, interval)
                cached = self.hourly.get(symbol)
                if cached and cached[0] == last_hour:
                    hour = cached[1]
                else:
                    hour = candles(symbol, "60")
                    if not hour or hour[-1].start != last_hour:
                        return "missing hourly candle", None
                    self.hourly[symbol] = (last_hour, hour)
            except ExchangeError as error:
                return error.message, None
            if not recent or recent[-1].start != candle:
                return "missing signal candle", None
            evaluate = strategy.trend_pullback if settings.bot_strategy == "trend_pullback" else strategy.evaluate
            signal = evaluate(symbol, recent, hour, row["turnover"], self.rules)
            if settings.bot_exit_policy in risk_exits.VERSIONS:
                signal = risk_exits.with_structure(signal, recent, hour)
            confirm = settings.bot_trend_confirm_minutes
            if signal is not None and confirm:
                # Only signals pay for the extra request; closed candles only.
                try:
                    higher = candles(symbol, str(confirm))
                except ExchangeError as error:
                    return error.message, None
                if not strategy.trend_confirmed(signal.side, higher):
                    unconfirmed.append(symbol)
                    return "evaluated", None
            return "evaluated", signal

        unconfirmed: list[str] = []
        pairs = [row for row in self.universe if row["symbol"] not in self.blocked]
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(check, pairs))
        counts = Counter(reason for reason, _ in results)
        evaluated = counts.pop("evaluated", 0)
        signals = [signal for _, signal in results if signal is not None]
        signals.sort(key=lambda signal: signal.turnover, reverse=True)
        message = f"Evaluated {evaluated}/{len(pairs)} pairs: {len(signals)} signal(s)."
        if unconfirmed:
            message += f" {len(unconfirmed)} not confirmed by the {settings.bot_trend_confirm_minutes}m trend."
        record(db, None, "scan", message, "warning" if counts else "info",
               exchange_name=self.venue_name, candle_start=candle, evaluated=evaluated, skipped=dict(counts), signals=[s.to_dict() for s in signals],
               unconfirmed=sorted(unconfirmed))
        log.info("%s Skipped: %s", message, dict(counts))
        return signals

    # ---- opening ----------------------------------------------------------------
    def protection_pending(self, trades):
        return self.venue_name == "BingX" and any(
            t.status != "pending" and (t.status == "closing" or
            (t.signal.get("stop_check") or {}).get("verified_at", 0) < self.clock() - 60)
            for t in trades)

    def cancel_duplicate_stops(self, db, trade, key, secret, order_ids):
        """Cancel extra copies of this trade's BingX stop (left behind when BingX timed out on earlier sends)."""
        cancelled = []
        for order_id in order_ids[:5]:  # a few per check, to stay clear of BingX's rate limit
            try:
                self.client.cancel_order(key, secret, trade.symbol, order_id)
                cancelled.append(order_id)
            except ExchangeError:
                pass  # tried again on the next check
        if cancelled:
            record(db, trade.user_id, "stop_duplicates_cancelled",
                   f"{trade.symbol}: cancelled {len(cancelled)} duplicate stop order(s).", trade_id=trade.id, order_ids=cancelled)

    def verify_stop(self, db, trade, position, key, secret):
        if self.venue_name != "BingX" or trade.status != "open":
            return
        state = trade.signal.get("stop_check") or {}
        source = "MARK_PRICE" if settings.bot_trigger_price == "MarkPrice" else "CONTRACT_PRICE"
        half = trade.signal.get("trend") or {}
        owned = trade.qty - (half.get("half_qty", 0) if half.get("half_pnl") is not None else 0)
        qty = min(owned, position["size"])
        if state.get("qty") == qty and self.clock() - state.get("verified_at", 0) < 25:
            return
        def save(**values):
            trade.signal = {**trade.signal, "stop_check": values}
            db.commit()
        def matches(rows):
            return [m for r in rows if (m := self.client.matching_stop([r], trade.symbol, trade.side, trade.stop_loss, qty, source))]
        # Every stop this trade sent, with when it was sent; kept so a glitchy open-orders list can't make us send more.
        placed = {str(k): v for k, v in (state.get("placed") or {}).items()}
        for old in (state.get("order_id"), state.get("submitted")):
            if old:
                placed.setdefault(str(old), int(self.clock()))
        state = {**state, "placed": placed}
        try:
            rows = self.client.open_orders(key, secret, trade.symbol)
            found = matches(rows)
            if found:
                match = str(state["order_id"]) if str(state.get("order_id")) in found else found[0]
                self.cancel_duplicate_stops(db, trade, key, secret, [m for m in found if m != match])
                save(verified_at=int(self.clock()), qty=qty, order_id=match, placed={match: placed.get(match, int(self.clock()))})
                return
            # BingX's open-orders list can come back incomplete while it is degraded. Ask about each stop
            # we already sent before sending another, or every glitch leaves one more stop on the exchange.
            waiting = False
            for order_id, sent_at in list(placed.items()):
                row = self.client.order_row(key, secret, trade.symbol, order_id)
                if row is None:
                    if self.clock() - sent_at < STOP_LOOKUP_GRACE:
                        waiting = True  # sent recently and not visible yet: wait rather than send a second one
                    else:
                        placed.pop(order_id)
                elif matches([row]):
                    save(verified_at=int(self.clock()), qty=qty, order_id=order_id, placed={order_id: sent_at})
                    return
                elif row.get("status") not in ("NEW", "PENDING", "PARTIALLY_FILLED"):
                    placed.pop(order_id)  # cancelled, filled or rejected: no longer protects the trade
            price = self.client.stop_reference(trade.symbol, source)
            crossed = price <= trade.stop_loss if trade.side == "Buy" else price >= trade.stop_loss
            rules = trade.signal["instrument"]
            size = bybit.format_step(qty, rules["qty_step"])
            if crossed:
                close = self.client.close_market(key, secret, trade.symbol, trade.side, size,
                                                 f"sm7x-sl-{trade.id}-{state.get('close_attempt', 0)}")
                trade.status, trade.exit_reason = "closing", "stop_loss"
                trade.signal = {**trade.signal, "close_order_id": close}
                record(db, trade.user_id, "trade_closing", f"{trade.symbol}: missing stop crossed at {price:g}.",
                       trade_id=trade.id)
                save()
                return
            if waiting or self.clock() < state.get("retry_at", 0):
                save(**state)
                return
            state = {**state, "retry_at": int(self.clock()) + 30}
            save(**state)
            order_id = self.client.place_stop(key, secret, trade.symbol, trade.side, size,
                                              bybit.format_step(trade.stop_loss, rules["tick"]), source)
            record(db, trade.user_id, "stop_submitted", f"{trade.symbol}: submitted stop at {trade.stop_loss:g}.",
                   trade_id=trade.id, order_id=order_id)
            placed[str(order_id)] = int(self.clock())
            state = dict(retry_at=int(self.clock())+30, submitted=order_id, placed=placed)
            save(**state)
            rows = self.client.open_orders(key, secret, trade.symbol)
            match = self.client.matching_stop(rows, trade.symbol, trade.side, trade.stop_loss, qty, source)
            if match:
                save(verified_at=int(self.clock()), qty=qty, order_id=match, placed={str(match): placed.get(str(match), int(self.clock()))})
        except ExchangeError as error:
            if state.get("error") != error.message:
                record(db, trade.user_id, "stop_unconfirmed", f"{trade.symbol}: {error.message}", "warning",
                       trade_id=trade.id)
            save(**{**state, "verified_at": 0, "error": error.message,
                    "retry_at": max(state.get("retry_at", 0), int(self.clock())+15)})

    def open_trades(self, db, bot: Bot, signals: list[strategy.Signal]) -> None:
        if not signals:
            return
        if self.site() == "main site" and not settings.bot_live_trading:
            raise ExchangeError("The bot does not trade on Bybit's main site until BOT_LIVE_TRADING=true is set in backend/.env.")
        connection, key, secret = self.keys(db, bot.user_id)
        tracked = db.scalars(select(BotTrade).where(BotTrade.user_id == bot.user_id, BotTrade.exchange_name == self.venue_name, BotTrade.status.in_(TRACKED))).all()
        active = [trade for trade in tracked if not trend.is_trend(trade)]  # the trend strategy has its own slots
        slots = settings.bot_max_positions - len(active)
        if slots <= 0:
            counts = Counter(trade.status for trade in active)
            for signal in signals:
                entry_decision(db, bot.user_id, "signal_skipped", "slots_full",
                               f"{signal.symbol}: all slots reserved (open: {counts['open']}, "
                               f"pending: {counts['pending']}, closing: {counts['closing']}).", signal.to_dict(),
                               slot_limit=settings.bot_max_positions, reserved_by_status=dict(counts))
            return

        held = {p["symbol"] for p in self.client.open_positions(key, secret)} | {t.symbol for t in tracked}
        stopped = self.recent_stops(db, bot.user_id)
        if settings.bot_margin_mode == "cross":
            self.client.ensure_margin_mode(key, secret)
        equity, available = self.client.trading_balance(key, secret)
        margin = equity * settings.bot_margin_percent / 100
        risk_budget = equity * settings.bot_risk_percent / 100
        if margin <= 0:
            message = "The Unified Trading balance is 0, so the bot cannot open trades. Move funds from Funding to Unified Trading on Bybit."
            for signal in signals:
                entry_decision(db, bot.user_id, "signal_skipped", "no_equity", message,
                               signal.to_dict(), equity=equity, available=available)
            if bot.last_error != message:
                record(db, bot.user_id, "no_balance", message, "warning")
            bot.last_error, bot.last_error_at = message, self.now()
            return

        for signal in signals:
            if self.protection_pending(tracked):
                return
            if slots <= 0:
                entry_decision(db, bot.user_id, "signal_skipped", "slots_full",
                               f"{signal.symbol}: earlier entries used the remaining slots.", signal.to_dict(),
                               slot_limit=settings.bot_max_positions)
                continue
            if signal.symbol in held:
                entry_decision(db, bot.user_id, "signal_skipped", "symbol_reserved",
                               f"{signal.symbol}: position or pending entry already exists.", signal.to_dict())
                continue
            if signal.symbol in stopped:
                until = stopped[signal.symbol]
                entry_decision(db, bot.user_id, "signal_skipped", "stop_cooldown",
                               f"{signal.symbol}: stop loss hit recently; trading it again after {until:%H:%M} UTC.",
                               signal.to_dict(), retry_at=until.isoformat())
                continue
            retry_at = self.rejected_until.get((bot.user_id, signal.symbol), 0)
            if retry_at > self.now_ms():
                entry_decision(db, bot.user_id, "signal_skipped", "recently_rejected",
                               f"{signal.symbol}: the exchange rejected the last entry; retrying after "
                               f"{datetime.fromtimestamp(retry_at / 1000, timezone.utc):%H:%M} UTC.", signal.to_dict(),
                               retry_at_ms=retry_at)
                continue
            if available <= 0:
                entry_decision(db, bot.user_id, "signal_skipped", "no_available_margin",
                               f"{signal.symbol}: available margin exhausted.", signal.to_dict(),
                               level="warning", available=available, margin_limit=margin)
                continue
            try:
                trade = self.open_one(db, bot, connection, key, secret, signal, min(margin, available), risk_budget)
            except ExchangeError as error:
                entry_decision(db, bot.user_id, "order_failed", "exchange_error",
                               f"{signal.symbol}: {error.message}", signal.to_dict(), level="error",
                               exchange_code=error.code, exchange_message=error.message)
                if error.status == 400 and settings.bot_reject_cooldown_minutes > 0:
                    # The exchange refused this order (not a network fault). Repeating the same
                    # order every scan only repeats the error, so pause the symbol for this account.
                    self.rejected_until[(bot.user_id, signal.symbol)] = (
                        self.now_ms() + settings.bot_reject_cooldown_minutes * 60_000)
                if "agreement" in error.message.lower():
                    # Stock and other special contracts need a signed agreement; never retry them.
                    self.blocked.add(signal.symbol)
                    record(db, None, "pair_blocked", f"{signal.symbol} left out of scans: Bybit requires a signed agreement to trade it.", "warning")
                db.commit()
                continue
            if trade is None:
                continue
            tracked.append(trade)
            slots -= 1
            available -= trade.margin + trade.qty * trade.entry_price * trade.signal["taker_fee_rate"]
            held.add(signal.symbol)
            bot.last_error = None
            db.commit()
            if trade.status == "open":  # a resting limit is announced once it fills
                self.notify(db, bot.user_id, self.tg.opened_text(trade), trade_id=trade.id)
            db.commit()

    def recent_stops(self, db, user_id) -> dict[str, datetime]:
        """Main-strategy coins whose last stop loss is inside the cooldown, with when each frees up."""
        minutes = settings.bot_stop_cooldown_minutes
        if minutes <= 0:
            return {}
        now = self.now()
        since = now - timedelta(minutes=minutes)
        trades = db.scalars(select(BotTrade).where(
            BotTrade.user_id == user_id, BotTrade.exchange_name == self.venue_name,
            BotTrade.exit_reason == "stop_loss", BotTrade.closed_at >= since)).all()
        until = {}
        for trade in trades:
            if trend.is_trend(trade) or trade.closed_at is None:
                continue
            closed = trade.closed_at if trade.closed_at.tzinfo else trade.closed_at.replace(tzinfo=timezone.utc)
            free = closed + timedelta(minutes=minutes)
            if free > now:
                until[trade.symbol] = max(until.get(trade.symbol, free), free)
        return until

    def open_one(self, db, bot, connection, key, secret, signal, margin, risk_budget, leverage_limit=None) -> BotTrade | None:
        def skip(reason, message, **details):
            entry_decision(db, bot.user_id, "signal_skipped", reason, f"{signal.symbol}: {message}",
                           signal.to_dict(), risk_budget=risk_budget, margin_limit=margin, **details)

        rules = self.instrument_rules.get(signal.symbol)
        if rules is None:
            skip("missing_instrument_rules", "instrument rules unavailable")
            return None
        maximum = (self.client.leverage_limit(key, secret, signal.symbol, signal.side)
                   if self.venue_name == "BingX" else rules["max_leverage"])
        leverage = min(settings.bot_leverage, maximum)
        if leverage_limit is not None:
            leverage = min(leverage, leverage_limit)
        take_profit, stop_loss = strategy.exits(signal.side, signal.price, signal.atr,
                                                settings.bot_take_profit_atr, settings.bot_stop_loss_atr,
                                                settings.bot_min_take_profit_percent, settings.bot_min_stop_loss_percent)
        fee_rate = self.client.taker_fee_rate(key, secret, signal.symbol)
        take_profit = strategy.net_profit_price(signal.side, signal.price, fee_rate,
                                                 settings.bot_net_take_profit_percent,
                                                 settings.bot_exit_cost_buffer_percent)
        # Rounded away from the entry, so neither lands on the entry price itself.
        take_profit = bybit.away_from(signal.price, take_profit, rules["tick"])
        stop_loss = bybit.away_from(signal.price, stop_loss, rules["tick"])
        sizing_stop = None
        exit_policy = None
        if settings.bot_exit_policy in risk_exits.VERSIONS:
            if self.site() == 'main site':
                raise ExchangeError(f'{settings.bot_exit_policy} is experimental: testnet or demo trading only.')
            try:
                stop_loss = risk_exits.structural_stop(signal.side, signal.price, signal.atr,
                    signal.structure_stop, rules['tick'], settings.bot_min_stop_loss_percent,
                    settings.bot_stop_loss_atr)
                if (settings.bot_demo_adaptive_stop and self.site() == 'demo trading'
                        and settings.bot_strategy == 'perp_spot_reference'
                        and settings.bot_exit_policy == 'risk_reward_v2'):
                    sizing_stop = stop_loss  # A tighter stop must not increase the position size.
                    floor = risk_exits.volatility_floor_percent(
                        signal.price, signal.atr, settings.bot_min_stop_loss_percent)
                    stop_loss = risk_exits.structural_stop(signal.side, signal.price, signal.atr,
                        signal.structure_stop, rules['tick'], floor, settings.bot_stop_loss_atr)
                exit_policy = risk_exits.policy_snapshot(signal.atr, stop_loss,
                    settings.bot_risk_slippage_percent, settings.bot_exit_cost_buffer_percent,
                    settings.bot_exit_policy, settings.bot_reward_risk,
                    settings.bot_trail_atr, settings.bot_trail_risk,
                    settings.bot_tp_trail_steps, settings.bot_tp_step_risk)
                if (settings.bot_demo_early_profit_trail and self.site() == 'demo trading'
                        and exit_policy['version'] == 'risk_reward_v2'):
                    exit_policy.update(trail_gap_cap_percent=0.05, trail_lock_percent=0.05)
                if (settings.bot_demo_adaptive_reward and self.site() == 'demo trading'
                        and settings.bot_strategy == 'perp_spot_reference'
                        and exit_policy['version'] == 'risk_reward_v2'):
                    exit_policy = risk_exits.fit_spot_reward(
                        signal.side, signal.price, fee_rate, rules['tick'], exit_policy, signal.target_limit)
                take_profit = risk_exits.plan(signal.side, signal.price, fee_rate, rules['tick'], exit_policy)['target']
            except ValueError as error:
                skip("invalid_exit_plan", str(error), stop_loss=stop_loss, fee_rate=fee_rate)
                return None
            if not risk_exits.has_target_room(signal.side, take_profit, signal.target_limit):
                direction = 1 if signal.side == "Buy" else -1
                skip("insufficient_target_room", f"insufficient room for fee-aware {exit_policy['reward_risk']:g}R target.",
                     target=take_profit, target_limit=signal.target_limit, stop_loss=stop_loss,
                     required_move_pct=direction * (take_profit / signal.price - 1) * 100,
                     available_move_pct=(direction * (signal.target_limit / signal.price - 1) * 100
                                         if signal.target_limit is not None else None),
                     reward_risk=exit_policy["reward_risk"], fee_rate=fee_rate,
                     slippage_pct=settings.bot_risk_slippage_percent)
                return None
        if stop_loss <= 0 or take_profit <= 0:
            skip("invalid_exit_price", "invalid exit price", stop_loss=stop_loss, target=take_profit)
            return None
        stop_percent = abs(signal.price - stop_loss) / signal.price * 100
        if settings.bot_max_stop_percent > 0 and stop_percent > settings.bot_max_stop_percent:
            skip("stop_too_wide", f"stop distance {stop_percent:.2f}% exceeds {settings.bot_max_stop_percent:g}%.",
                 stop_loss=stop_loss, stop_percent=stop_percent, max_stop_percent=settings.bot_max_stop_percent)
            return None

        unit_risk = strategy.stop_loss_cost(signal.price, stop_loss, fee_rate,
                                             settings.bot_risk_slippage_percent)
        if settings.bot_max_risk_usdt is not None:
            risk_budget = min(risk_budget, settings.bot_max_risk_usdt)
        if unit_risk <= 0 or risk_budget <= 0 or margin <= 0:
            skip("invalid_risk_inputs", "nonpositive risk or margin", unit_risk=unit_risk)
            return None
        # Reserve entry fees as well as margin, and always round quantity down.
        max_notional = margin / (1 / leverage + fee_rate)
        sizing_risk = (strategy.stop_loss_cost(signal.price, sizing_stop, fee_rate,
                        settings.bot_risk_slippage_percent) if sizing_stop is not None else unit_risk)
        price = signal.price
        limit = settings.bot_entry_order == "limit"
        quote = None
        depth = None
        capacity_qty = rules["max_market_qty"]
        # Demo venues whose trailing exit is a worker market close: check before entry that the
        # exit-side book can fill the first trailing exit in profit (app/bot/exit_depth.py).
        depth_gate = self.venue_name in ("BingX", "WEEX") and self.site() == "demo trading"
        if self.venue_name == "BingX":
            self.client.prepare_leverage(key, secret, signal.symbol, leverage, signal.side)
            available_qty, available_value = self.client.entry_capacity(key, secret, signal.symbol, signal.side, leverage)
            capacity_qty = min(capacity_qty, available_qty)
            max_notional = min(max_notional, available_value)
        if depth_gate:
            if not exit_policy:
                skip("missing_exit_policy", "no trailing exit plan for depth check")
                return None
            try:
                snapshot = self.client.entry_quote(signal.symbol, with_depth=True)
                if -3000 <= self.now_ms() - snapshot["exchange_ms"] <= 5000:
                    quote = dict(snapshot)
                    depth = quote.pop("depth", None)
            except ExchangeError:
                pass
            if quote is None or not depth:
                skip("unusable_exit_depth", "fresh exit depth unavailable")
                return None
        if self.venue_name == "BingX":
            if limit:
                if quote is None:
                    quote = self.client.entry_quote(signal.symbol)
                buy = signal.side == "Buy"
                if quote["bid"] >= quote["ask"] or not -3000 <= self.now_ms() - quote["exchange_ms"] <= 5000:
                    skip("unusable_entry_quote", "no fresh two-sided entry quote")
                    return None
                price = (bybit.floor_to_step(min(price, quote["bid"]), rules["tick"]) if buy else
                         bybit.ceil_to_step(max(price, quote["ask"]), rules["tick"]))
                if not min(stop_loss, take_profit) < price < max(stop_loss, take_profit):
                    skip("entry_outside_exits", "fresh maker price outside the planned exits", price=price)
                    return None
        max_qty = min(max_notional / max(price, signal.price), capacity_qty)
        bingx_demo_risk = (self.venue_name == "BingX" and self.site() == "demo trading"
                           and settings.bot_sizing_mode == "risk")
        if bingx_demo_risk:
            # Reserve half the configured budget for worse-than-modeled stop fills.
            risk_budget *= .5
            unit_risk = strategy.stop_loss_cost(price, stop_loss, fee_rate, settings.bot_risk_slippage_percent)
            sizing_risk = max(sizing_risk, unit_risk)
        if settings.bot_sizing_mode == "risk":
            max_qty = min(max_qty, risk_budget / sizing_risk)
        qty = bybit.floor_to_step(max_qty, rules["qty_step"])
        if qty <= 0 or qty < rules["min_qty"] or qty * price < rules["min_notional"]:
            skip("below_order_minimum", "quantity is below the exchange minimum.",
                 qty=qty, min_qty=rules["min_qty"], qty_step=rules["qty_step"],
                 notional=qty * price, min_notional=rules["min_notional"], leverage=leverage)
            return None
        if limit and self.site() == "main site":
            raise ExchangeError("Limit entries are experimental: testnet or demo trading only.")
        try:
            if self.venue_name != "BingX":
                self.client.set_leverage(key, secret, signal.symbol, leverage)
            link_id = f"sm7x-{bot.user_id}-{secrets.token_hex(6)}"
            paper_entry = {}
            if exit_policy and self.site() == "demo trading":
                if self.venue_name == "BingX" and exit_policy["version"] == "risk_reward_v2":
                    # BingX trails from +0.5R; the depth check below evaluates that real first exit.
                    exit_policy = {**exit_policy, "comparison_activation_risk": exit_policy["activation_risk"],
                                   "activation_risk": 0.5}
                # Use only information known before submission; fill reconciliation revises exit levels.
                try:
                    plan = risk_exits.plan(signal.side, price, fee_rate, rules["tick"], exit_policy)
                except ValueError:
                    if depth_gate:
                        skip("invalid_trailing_plan", "cannot evaluate trailing exit")
                        return None
                    plan = None
                if plan:
                    paper_entry["paper_entry"] = {
                        "decision_ms": self.now_ms(), "planned_loss": qty * plan["unit_risk"],
                        **risk_exits.first_trailing_exit(signal.side, price, qty, fee_rate, exit_policy, plan),
                        "trail_enabled": plan["trail_enabled"],
                    }
                    if depth_gate:
                        paper = paper_entry["paper_entry"]
                        paper["exit_depth"] = exit_depth.decision(
                            signal.side, price, qty, fee_rate, rules, exit_policy, paper, quote, depth, enforce=True)
                        evaluation = paper["exit_depth"]
                        if evaluation["action"] not in ("keep", "reduce"):
                            skip("exit_depth_gate", "projected trailing exit failed the liquidity or reward check",
                                 evaluation=evaluation)
                            return None
                        if evaluation["action"] == "reduce":
                            qty = evaluation["paper_qty"]
                            paper.update(planned_loss=qty * plan["unit_risk"],
                                         **risk_exits.first_trailing_exit(signal.side, price, qty, fee_rate, exit_policy, plan))
            multiple = settings.bot_min_turnover_multiple
            if multiple > 0 and signal.turnover < multiple * qty * price:
                skip("low_volume_for_size", f"24h volume {signal.turnover:,.0f} USDT is under {multiple:g}x "
                     f"the {qty * price:,.0f} USDT position.", turnover=signal.turnover,
                     position_value=qty * price, min_multiple=multiple)
                return None
            position_margin = qty * price / leverage
            risk = {"budget_usdt": risk_budget if settings.bot_sizing_mode == "risk" else None, "estimated_loss_usdt": qty * unit_risk,
                    "slippage_percent": settings.bot_risk_slippage_percent}
            if bingx_demo_risk:
                risk.update(sizing_version="bingx_half_budget_v1", planned_qty=qty,
                            planned_stop=stop_loss, planned_loss_usdt=qty * unit_risk)
            sizes = (bybit.format_step(qty, rules["qty_step"]), bybit.format_step(take_profit, rules["tick"]),
                     bybit.format_step(stop_loss, rules["tick"]))
            entry_order = None
            if limit:
                try:
                    if quote is None:
                        quote = self.client.entry_quote(signal.symbol)
                except ExchangeError as error:
                    if self.venue_name != "Bybit":
                        raise
                    quote = {"error": error.message}
                order_id = self.client.open_limit(key, secret, signal.symbol, signal.side, sizes[0],
                                                  bybit.format_step(price, rules["tick"]), sizes[1], sizes[2], link_id)
                wait = max(1, settings.bot_candle_minutes)
                entry_order = {"quote": quote, "type": "limit", "time_in_force": "PostOnly", "price": price,
                               "expires_at": (self.now() + timedelta(minutes=wait)).isoformat()}
            else:
                order_id = self.client.open_market(key, secret, signal.symbol, signal.side, *sizes, link_id)
        except ExchangeError as error:
            if self.venue_name == "BingX" and limit and error.code == 101215:
                skip("post_only_would_cross", "quote moved before maker entry was accepted", price=price, quote=quote)
                return None
            # Bybit can reject this order size with a lower account risk-tier ceiling.
            hint = re.search(r"leverage to (\d+(?:\.\d+)?) or below", error.message, re.I)
            if error.code != 110090 or leverage_limit is not None or not hint:
                raise
            ceiling = float(hint.group(1))
            if not 1 <= ceiling < leverage:
                raise
            return self.open_one(db, bot, connection, key, secret, signal, margin, risk_budget, ceiling)
        trade = BotTrade(
            user_id=bot.user_id, exchange_name=connection.exchange_name, network=self.site(),
            symbol=signal.symbol, side=signal.side, qty=qty, leverage=leverage, margin=position_margin,
            entry_price=price, take_profit=take_profit, stop_loss=stop_loss,
            status="pending" if limit else "open", order_id=order_id, order_link_id=link_id,
            signal={**signal.to_dict(), **paper_entry, "tp_atr_distance": signal.atr * settings.bot_take_profit_atr,
                    "tp_floor_pct": settings.bot_min_take_profit_percent, "taker_fee_rate": fee_rate, "risk": risk,
                    "instrument": {"tick": rules["tick"], "qty_step": rules["qty_step"]},
                    **({'exit_policy': exit_policy} if exit_policy else {}),
                    **({'entry_order': entry_order} if entry_order else {})}, opened_at=self.now(),
        )
        db.add(trade)
        db.commit()  # Keep the accepted order recoverable if a later exchange read fails.
        if limit:
            record(db, bot.user_id, "order_placed",
                   f"Limit {'long' if signal.side == 'Buy' else 'short'} {signal.symbol} at {price:g}, "
                   f"waiting up to {max(1, settings.bot_candle_minutes)} min for a fill.",
                   trade_id=trade.id, order_id=order_id, qty=qty, signal=signal.to_dict(), quote=quote)
            return trade
        self.after_fill(db, bot, key, secret, trade, rules)
        return trade

    def after_fill(self, db, bot, key, secret, trade: BotTrade, rules: dict) -> None:
        """Size the exits to Bybit's real fill, register the trail and announce the trade."""
        for position in self.client.open_positions(key, secret):
            if position["symbol"] == trade.symbol and position["side"] == trade.side:
                self.verify_stop(db, trade, position, key, secret)
                if trade.status == "closing":
                    return
                self.sync_fill_target(db, bot, key, secret, trade, position, rules)
        self.capture_entry_fees(db, key, secret, trade)
        trailing = self.add_trailing_stop(db, bot, key, secret, trade, rules)
        if trailing:
            trade.signal = {**trade.signal, "trailing": trailing}
            self.release_profit_cap(db, bot, key, secret, trade)
        db.flush()
        record(db, bot.user_id, "trade_opened",
               f"Opened {'long' if trade.side == 'Buy' else 'short'} {trade.symbol} at {trade.entry_price:g}.",
               trade_id=trade.id, order_id=trade.order_id, qty=trade.qty, leverage=trade.leverage,
               margin=trade.margin, take_profit=trade.take_profit, stop_loss=trade.stop_loss,
               signal={k: v for k, v in (trade.signal or {}).items() if k in strategy.Signal.__dataclass_fields__})

    def manage_pending(self, db, bot: Bot, key: str, secret: str, trade: BotTrade) -> None:
        """Wait for a resting limit entry; cancel it after one signal candle.
        A partial fill becomes a normal trade for the filled size."""
        if self.venue_name == "BingX" and trade.signal.get("order_check_after", 0) > self.clock():
            return
        order = self.client.order_state(key, secret, trade.symbol, self.order_ref(trade))
        expires = datetime.fromisoformat(trade.signal["entry_order"]["expires_at"])
        due = self.now() >= expires or bot.status == "stopping"
        status = order["status"] if order else None
        if self.venue_name == "BingX" and order and order["filled_qty"] > 0:
            due = True  # Protect a partial fill immediately after cancelling the unfilled remainder.
        cancel_requested = status not in FINISHED_ORDER and due
        if cancel_requested and (order is not None or self.venue_name != "BingX"):
            try:
                self.client.cancel_order(key, secret, trade.symbol, self.order_ref(trade))
            except ExchangeError as error:
                if self.venue_name != "BingX" or error.code not in (109421, 109429):
                    raise
                # A cancel racing a fill/expiry must be reconciled with the final order status.
                trade.signal = {**trade.signal, "order_check_after": int(self.clock()) + 30}
            order = self.client.order_state(key, secret, trade.symbol, self.order_ref(trade))
            status = order["status"] if order else None
        if order is None:
            if self.venue_name == "BingX":
                # Keep the slot until history confirms the fill or cancellation.
                trade.signal = {**trade.signal, "order_check_after": int(self.clock()) + 30}
                return
            if self.now() < expires + timedelta(minutes=5):
                return  # a brand-new order can lag in Bybit's lists
            # No order record: trust the position itself rather than orphan a fill.
            position = next((p for p in self.client.open_positions(key, secret)
                             if p["symbol"] == trade.symbol and p["side"] == trade.side and p["size"] > 0), None)
            order = {"status": "Unknown", "filled_qty": position["size"] if position else 0.0,
                     "avg_price": position["entry_price"] if position else 0.0}
            filled = order["filled_qty"]
        elif status in FINISHED_ORDER:
            filled = order["filled_qty"]
        else:
            return  # still resting (or partly filled) before the deadline
        if filled <= 0:
            reason = order.get("reject_reason")
            if reason in (None, "", "EC_NoError", "UNKNOWN"):
                if status is None:
                    reason = "order_state_unknown"
                elif cancel_requested:
                    reason = "bot_stopping" if bot.status == "stopping" else "entry_timeout"
                else:
                    reason = order.get("cancel_type") or status
            snapshot = {k: v for k, v in trade.signal.items() if k in strategy.Signal.__dataclass_fields__}
            snapshot.update(symbol=trade.symbol, side=trade.side)
            entry_decision(db, bot.user_id, "order_expired" if reason == "entry_timeout" else "order_cancelled",
                           reason, f"{trade.symbol}: unfilled entry ({reason}).", snapshot,
                           order_status=status, order_id=trade.order_id, order_link_id=trade.order_link_id,
                           entry=trade.entry_price, qty=trade.qty, entry_order=trade.signal.get("entry_order"),
                           reject_reason=order.get("reject_reason"), cancel_type=order.get("cancel_type"))
            db.delete(trade)
            return
        trade.status, trade.qty, trade.opened_at = "open", filled, self.now()  # hold time starts at the fill
        if order.get("avg_price"):
            trade.entry_price = order["avg_price"]
        trade.margin = trade.entry_price * trade.qty / trade.leverage
        rules = self.instrument_rules.get(trade.symbol) or (trade.signal or {}).get("instrument")
        if rules:
            self.after_fill(db, bot, key, secret, trade, rules)
        else:
            record(db, bot.user_id, "trade_opened",
                   f"Opened {'long' if trade.side == 'Buy' else 'short'} {trade.symbol} at {trade.entry_price:g}.",
                   trade_id=trade.id, qty=trade.qty)
        db.commit()
        self.notify(db, bot.user_id, self.tg.opened_text(trade), trade_id=trade.id)

    def capture_entry_fees(self, db, key, secret, trade):
        # Keep risk estimates conservative. Actual fees are audit data, not another
        # deduction from Bybit's already-net closedPnl.
        if (trade.signal or {}).get("entry_fees", {}).get("complete"):
            return
        try:
            fills = self.client.entry_executions(key, secret, trade.symbol, self.order_ref(trade))
        except ExchangeError as error:
            log.warning("Entry fee lookup for trade %s failed: %s", trade.id, error.message)
            return  # management continues; next cycle retries delayed exchange data
        if not fills:
            return
        totals = {}
        for fill in fills:
            currency = fill["fee_currency"]
            totals[currency] = totals.get(currency, 0.0) + fill["fee"]
        complete = sum(f["qty"] for f in fills) >= trade.qty * (1 - 1e-8)
        trade.signal = {**trade.signal, "entry_fees": {
            "fills": fills, "totals": totals, "complete": complete,
            "all_maker": all(f["is_maker"] is True for f in fills),
        }}

    def sync_fill_target(self, db, bot, key, secret, trade, position, rules):
        """Apply the entry rule's profit distance to the exchange's average fill."""
        fill = position["entry_price"]
        if self.venue_name == "Bybit":
            trade.qty = position["size"]
        elif position["size"] != trade.qty:
            # A manual fill can change the account position average. Keep our order fill.
            fill = trade.entry_price
        if fill <= 0:
            return
        trade.entry_price = fill
        trade.margin = fill * trade.qty / trade.leverage
        signal = trade.signal or {}
        if not rules:
            return
        fee_rate = signal.get("taker_fee_rate")
        if fee_rate is None:
            try:
                fee_rate = self.client.taker_fee_rate(key, secret, trade.symbol)
            except ExchangeError as error:
                record(db, bot.user_id, "fee_lookup_failed", f"{trade.symbol}: {error.message}", "warning")
                return
            signal = {**signal, "taker_fee_rate": fee_rate}
            trade.signal = signal
        if signal.get("risk"):
            risk = signal["risk"]
            signal = {**signal, "risk": {**risk, "estimated_loss_usdt": trade.qty * strategy.stop_loss_cost(
                fill, trade.stop_loss, fee_rate, risk["slippage_percent"])}}
            trade.signal = signal
        if self.venue_name != "Bybit":
            return  # The exchange holds the bracket submitted with the entry.
        raw = strategy.net_profit_price(trade.side, fill, fee_rate,
                                        settings.bot_net_take_profit_percent,
                                        settings.bot_exit_cost_buffer_percent)
        tick = rules["tick"]
        target = bybit.away_from(fill, raw, tick)
        if signal.get('exit_policy'):
            try:
                target = risk_exits.plan(trade.side, fill, fee_rate, tick, signal['exit_policy'],
                                         signal.get('tp_steps', 0))['target']
            except ValueError as error:
                record(db, bot.user_id, 'exit_plan_failed', f'{trade.symbol}: {error}', 'warning', trade_id=trade.id)
                return  # preserve accepted exchange SL/TP; never loosen SL after a fill
        if target <= 0:
            return
        if not signal.get('exit_policy') and settings.bot_trailing_profit and settings.bot_trailing_distance_percent > 0 and signal.get("floating_tp"):
            trade.take_profit = target  # reporting milestone, with the exit handled by Bybit's trail
            trade.signal = {**signal, "tp_fill": fill, "net_tp_percent": settings.bot_net_take_profit_percent}
            return
        if signal.get("tp_fill") == fill and trade.take_profit == target and position.get("take_profit") == target:
            return
        if position.get("take_profit") != target:
            try:
                self.client.set_take_profit(key, secret, trade.symbol, bybit.format_step(target, tick))
            except ExchangeError as error:
                if signal.get("tp_error") != error.message:
                    trade.signal = {**signal, "tp_error": error.message}
                    record(db, bot.user_id, "tp_update_failed", f"{trade.symbol}: {error.message}", "warning")
                return
        if target != trade.take_profit:
            record(db, bot.user_id, "tp_updated", f"{trade.symbol}: TP updated to {target:g} for average fill {fill:g}.",
                   trade_id=trade.id, previous=trade.take_profit, target=target, fill=fill)
        trade.take_profit = target
        net_percent = settings.bot_net_take_profit_percent
        if signal.get('exit_policy'):
            sign = 1 if trade.side == 'Buy' else -1
            net_percent = (sign*(target-fill)-fee_rate*(target+fill))/fill*100
        trade.signal = {**signal, "tp_fill": fill, "net_tp_percent": net_percent}
        trade.signal.pop("tp_error", None)
        trade.signal.pop("floating_tp", None)

    def release_profit_cap(self, db, bot, key, secret, trade):
        """Remove the fixed TP only after exchange trailing setup succeeded."""
        if self.venue_name != "Bybit" or (trade.signal or {}).get('exit_policy'):
            return  # risk-reward trades retain a real exchange TP alongside trailing
        if not settings.bot_trailing_profit or not (trade.signal or {}).get("trailing"):
            return
        if trade.signal.get("floating_tp"):
            return
        try:
            self.client.set_take_profit(key, secret, trade.symbol, "0")
        except ExchangeError as error:
            if trade.signal.get("tp_release_error") != error.message:
                record(db, bot.user_id, "tp_release_failed", f"{trade.symbol}: {error.message}", "warning")
                trade.signal = {**trade.signal, "tp_release_error": error.message}
            return
        trade.signal = {**trade.signal, "floating_tp": True}
        trade.signal.pop("tp_release_error", None)
        record(db, bot.user_id, "profit_trail", f"{trade.symbol}: trailing exit enabled; profit milestone {trade.take_profit:g}.",
               trade_id=trade.id, milestone=trade.take_profit)

    def add_trailing_stop(self, db, bot, key, secret, trade: BotTrade, rules: dict) -> dict | None:
        """Ask Bybit to trail the stop once the trade is in profit. A failure is logged;
        the trade keeps its fixed take-profit and stop."""
        if settings.bot_trailing_distance_percent <= 0:
            return None
        tick = rules["tick"]
        distance = max(tick, bybit.round_to_step(trade.entry_price * settings.bot_trailing_distance_percent / 100, tick))
        fee = (trade.signal or {}).get("taker_fee_rate")
        if fee is None:
            return None  # sync_fill_target retries the fee lookup
        lock_price = strategy.net_profit_price(trade.side, trade.entry_price, fee,
                                               settings.bot_trailing_lock_percent,
                                               settings.bot_exit_cost_buffer_percent)
        minimum = trade.entry_price * settings.bot_trailing_activate_percent / 100
        if trade.side == "Buy":
            raw = max(lock_price + distance, trade.entry_price + minimum)
        else:
            raw = min(lock_price - distance, trade.entry_price - minimum)
        active = bybit.away_from(trade.entry_price, raw, tick)
        if (trade.signal or {}).get('exit_policy'):
            try:
                plan = risk_exits.plan(trade.side, trade.entry_price, fee, tick, trade.signal['exit_policy'])
            except ValueError:
                return None
            if not plan['trail_enabled']:
                return None
            distance, active = plan['distance'], plan['activation']
        config = {"distance": distance, "active_price": active, "entry_price": trade.entry_price}
        signal = trade.signal or {}
        registered = signal.get("trailing") or {}
        if all(registered.get(k) == v for k, v in config.items()):
            return registered  # preserve the exchange's best price across worker cycles
        if self.venue_name != "Bybit":
            policy = signal.get("exit_policy") or {}
            if self.venue_name == "BingX" and "comparison_activation_risk" in policy:
                baseline = {**policy, "activation_risk": policy["comparison_activation_risk"]}
                earlier = risk_exits.plan(trade.side, trade.entry_price, fee, tick, baseline)
                config["comparison"] = {"active_price": earlier["activation"], "distance": earlier["distance"]}
            return {**config, "managed_by": "worker"}
        retry = signal.get("trailing_retry") or {}
        if retry.get("config") == config and self.clock() < retry["after"]:
            return None
        try:
            mode = self.client.set_trailing_stop(key, secret, trade.symbol, bybit.format_step(distance, tick),
                                                 bybit.format_step(active, tick), side=trade.side)
        except ExchangeError as error:
            attempts = retry["attempts"] + 1 if retry.get("config") == config else 1
            delay = 10 * min(attempts, 3)
            trade.signal = {**signal, "trailing_retry": {
                "config": config, "attempts": attempts, "after": self.clock() + delay, "code": error.code}}
            if attempts == 1 or retry.get("code") != error.code:
                record(db, bot.user_id, "trailing_failed", f"{trade.symbol}: trailing stop not set ({error.message}).",
                       "warning", trade_id=trade.id)
            return None
        if retry:
            trade.signal = {k: v for k, v in signal.items() if k != "trailing_retry"}
        if mode == "immediate":
            config["immediate"] = True
            message = f"{trade.symbol}: trail started immediately after crossing {active:g}, distance {distance:g}."
        else:
            message = f"{trade.symbol}: trail activates at {active:g}, distance {distance:g}."
        record(db, bot.user_id, "trailing_updated", message, trade_id=trade.id, **config)
        return config

    # ---- trend strategy (app/bot/trend.py) -------------------------------------------
    def closed_trend_candle(self, tf: Timeframe = FOUR_HOUR_TF) -> int:
        return (self.now_ms() - GRACE_MS) // tf.candle_ms * tf.candle_ms - tf.candle_ms

    def trend_cycle(self, db, bots, tf: Timeframe = FOUR_HOUR_TF) -> None:
        """Once per closed candle of the pool (4h or 1h): close its trades whose exit signal is due,
        then open new ones for each enabled strategy of the pool (trend, then Donchian)."""
        state = self.cycles[tf.name]
        self.retry_deferred_entries(db, tf)
        candle = self.closed_trend_candle(tf)
        if candle == state.last_candle or self.clock() < state.retry_after:
            return
        open_symbols = set(db.scalars(select(BotTrade.symbol).where(
            BotTrade.exchange_name == self.venue_name, BotTrade.status.in_(ACTIVE),
            BotTrade.signal["strategy"].as_string().in_(tf.strategies))).all())
        running = [bot for bot in bots if bot.status == "running"]
        if not running and not open_symbols:
            return
        args = (db, candle, open_symbols) if tf is FOUR_HOUR_TF else (db, candle, open_symbols, tf)
        readings = self.guard(db, None, self.scan_trend, *args)
        if readings is None:
            state.retry_after = self.clock() + 60
            return
        state.last_candle = candle
        for bot in bots:
            self.guard(db, bot, self.trend_exits, db, bot, readings)
        late_ms = self.now_ms() - (candle + tf.candle_ms)
        if late_ms > tf.entry_window_ms:
            # e.g. the worker restarted mid-candle: never enter long after the signal.
            log.info("%s %s entries skipped: candle closed %d min ago", self.venue_name, tf.name, late_ms // 60_000)
            return
        deferred = []
        for spec in tf.specs:
            if not spec.enabled:
                continue
            for bot in running:
                if bot.status == "running":
                    waiting = self.guard(db, bot, self.open_trend_trades, db, bot, readings.get(spec.strategy, {}), spec,
                                         False, readings.get(trend.MARKET_KEY))
                    if isinstance(waiting, list) and waiting:
                        deferred.append((spec.strategy, bot.id, waiting))
        state.deferred = (candle, readings, deferred) if deferred else None
        if deferred:
            log.info("%s entries waiting for a stop confirmation: %s", self.venue_name,
                     {s: w for s, _, w in deferred})

    def retry_deferred_entries(self, db, tf: Timeframe = FOUR_HOUR_TF) -> None:
        """Entries held back because a just-opened BingX position's stop was not confirmed yet are
        retried every DEFER_RETRY_SECONDS until the entry window closes; then they are recorded as skipped."""
        state = self.cycles[tf.name]
        if not state.deferred or self.clock() < state.deferred_retry_after:
            return
        state.deferred_retry_after = self.clock() + DEFER_RETRY_SECONDS
        candle, readings, deferred = state.deferred
        elapsed = self.now_ms() - (candle + tf.candle_ms)
        if elapsed > tf.entry_window_ms:  # never enter late: record what was not taken
            for strategy, bot_id, waiting in deferred:
                bot = db.get(Bot, bot_id)
                spec = next(s for s in ALL_SPECS if s.strategy == strategy)
                for symbol in waiting:
                    reading = readings.get(strategy, {}).get(symbol)
                    if bot is not None and reading is not None:
                        entry_decision(db, bot.user_id, "signal_skipped", "protection_pending",
                                       f"{spec.label} {symbol}: the stop of a position opened just before was not "
                                       "confirmed on the exchange before the entry window closed.",
                                       dict(symbol=symbol, side=reading.entry_side, **reading.to_dict()),
                                       strategy=strategy, exit_policy="trend_breakeven_flip")
            db.commit()
            state.deferred = None
            return
        final = elapsed > tf.entry_window_ms - DEFER_RETRY_SECONDS * 1000
        still = []
        for strategy, bot_id, waiting in deferred:
            bot = db.get(Bot, bot_id)
            spec = next(s for s in ALL_SPECS if s.strategy == strategy)
            if bot is None or bot.status != "running" or not spec.enabled:
                continue
            subset = {s: r for s, r in readings.get(strategy, {}).items() if s in waiting}
            left = self.guard(db, bot, self.open_trend_trades, db, bot, subset, spec, final, readings.get(trend.MARKET_KEY))
            if isinstance(left, list) and left:
                still.append((strategy, bot_id, left))
        state.deferred = (candle, readings, still) if still and not final else None

    def market_4h(self) -> dict | None:
        """BTC's side of its 4h EMA on the last closed 4h candle, for the 1h pool (None when unknown)."""
        if settings.bot_market_filter_ema <= 0:
            return None
        try:
            bars = to_candles(self.client.candles(trend.MARKET_SYMBOL, trend.INTERVAL, trend.BARS, self.now_ms()))
        except (ExchangeError, ValueError, TypeError, IndexError) as error:
            log.warning("%s BTC 4h candles unavailable for the 1h pool: %s", self.venue_name, error)
            return None
        if not bars or bars[-1].start != self.closed_trend_candle():
            return None
        return trend.market_direction(bars, settings.bot_market_filter_ema, settings.bot_market_filter_stall_bars)

    def scan_trend(self, db, candle: int, open_symbols=frozenset(), tf: Timeframe = FOUR_HOUR_TF) -> dict:
        """Read each coin's closed candles of the pool once; returns {strategy: {symbol: reading}} for
        trend and Donchian of that pool, plus the market direction under trend.MARKET_KEY."""
        self.refresh_market(db)
        readings, skipped = {}, {}
        channels, market = {}, None
        trend_spec, donchian_spec = tf.specs[:2]
        thrusts = {}
        for symbol in dict.fromkeys(trend.SYMBOLS + tuple(sorted(open_symbols))):
            if symbol not in self.instrument_rules:
                skipped[symbol] = "not listed"
                continue
            try:
                bars = to_candles(self.client.candles(symbol, tf.interval, trend.BARS, self.now_ms()))
            except (ExchangeError, ValueError, TypeError, IndexError) as error:
                skipped[symbol] = getattr(error, "message", None) or str(error)
                continue
            if not bars or bars[-1].start != candle:
                skipped[symbol] = f"stale {tf.name} candle"
                continue
            reading = trend.read(bars)
            if reading is None:
                skipped[symbol] = f"needs {trend.MIN_BARS} candles"
                continue
            readings[symbol] = reading
            if symbol == trend.MARKET_SYMBOL and tf is FOUR_HOUR_TF:
                market = trend.market_direction(bars, settings.bot_market_filter_ema, settings.bot_market_filter_stall_bars)
            channel = donchian.read(bars)
            if channel is not None:
                channels[symbol] = channel
            if tf is HOURLY_TF:
                candle_read = thrust.read(bars)
                if candle_read is not None:
                    thrusts[symbol] = candle_read
            time.sleep(0.1)
        if tf is not FOUR_HOUR_TF:
            market = self.market_4h()  # the 1h pool follows BTC's 4h side, as in the backtest
        found = {trend_spec.strategy: readings, donchian_spec.strategy: channels, trend.MARKET_KEY: market}
        if tf is HOURLY_TF:
            found[thrust.STRATEGY_1H] = thrusts
        if settings.bot_market_filter_ema > 0:
            note = (f" BTC {'above' if market['side'] == 'Buy' else 'below'} its EMA{market['period']} "
                    f"({market['close']:g} vs {market['ema']:.6g}): {'longs' if market['side'] == 'Buy' else 'shorts'} only"
                    + (f", up to {against_allowance(market)} open against it" if against_allowance(market) else "")
                    + (f" (BTC made no new {'low' if market['side'] == 'Sell' else 'high'} in {market['stall_hours']}h)."
                       if market.get("stall") else ".")
                    if market else " BTC direction unknown: no market filter this candle.")
        else:
            note = ""
        for spec in tf.specs:
            got = found[spec.strategy]
            entries = sorted((s for s, r in got.items() if r.entry_side and s in spec.module.SYMBOLS),
                             key=lambda s: spec.module.PRIORITY[s])
            title = spec.label if spec.label.endswith(tf.name) else f"{spec.label} {tf.name}"
            message = (f"{title} scan: {len(got)} coins read, {len(entries)} signal(s)"
                       + (f": {', '.join(f'{s} {got[s].entry_side}' for s in entries)}." if entries else "."))
            if not spec.enabled:
                message += " (strategy off: no new entries)"
            message += note
            record(db, None, "trend_scan", message, exchange_name=self.venue_name, strategy=spec.strategy,
                   candle_start=candle, candle_ms=tf.candle_ms, markets=len(got), market=market, signals=[dict(symbol=s, side=got[s].entry_side, **got[s].to_dict())
                                                 for s in entries], skipped=skipped)
            log.info("%s %s skipped: %s", self.venue_name, message, skipped)
        return found

    def trend_exits(self, db, bot: Bot, readings: dict) -> None:
        """readings: {strategy: {symbol: reading}}; each 4h trade follows its own strategy's exit."""
        trades = [t for t in db.scalars(select(BotTrade).where(
            BotTrade.user_id == bot.user_id, BotTrade.exchange_name == self.venue_name,
            BotTrade.status == "open")).all() if trend.is_trend(t)]
        due = []
        for t in trades:
            reading = (readings.get(trend.strategy_of(t)) or {}).get(t.symbol)
            if reading is not None and reading.exit_due(t.side):
                due.append((t, reading))
        if not due:
            return
        _, key, secret = self.keys(db, bot.user_id)
        positions = {(p["symbol"], p["side"]): p for p in self.client.open_positions(key, secret)}
        for trade, reading in due:
            position = positions.get((trade.symbol, trade.side))
            if position and position["size"] > 0:
                trade.signal = {**trade.signal, "exit_reading": reading.to_dict()}
                self.close_trend(db, bot, key, secret, trade, position, "trend_flip")

    def open_trend_trades(self, db, bot: Bot, readings: dict, spec: FourHour = TREND, final: bool = False,
                          market: dict | None = None):
        """readings: {symbol: reading} of one 4h strategy; it fills only its own slots. market (from
        trend.market_direction) limits entries to its side, except for BOT_MARKET_FILTER_AGAINST_MAX open
        positions against it (both 4h strategies together); a skipped coin does not take a slot.
        Returns the symbols still waiting when a BingX stop is not confirmed yet (trend_cycle retries
        them inside the entry window); with final=True they are recorded as skipped instead."""
        entries = sorted((s for s, r in readings.items() if r.entry_side and s in spec.module.SYMBOLS),
                         key=lambda s: spec.module.PRIORITY[s])
        if not entries:
            return
        if self.site() == "main site" and not settings.bot_live_trading:
            raise ExchangeError("The bot does not trade on the main site until BOT_LIVE_TRADING=true is set.")
        connection, key, secret = self.keys(db, bot.user_id)
        tracked = db.scalars(select(BotTrade).where(BotTrade.user_id == bot.user_id, BotTrade.exchange_name == self.venue_name,
                                                    BotTrade.status.in_(TRACKED))).all()
        slots = spec.max_positions - sum(1 for t in tracked if trend.strategy_of(t) == spec.strategy)
        held = {p["symbol"] for p in self.client.open_positions(key, secret)} | {t.symbol for t in tracked}
        if settings.bot_margin_mode == "cross":
            self.client.ensure_margin_mode(key, secret)
        equity, available = self.client.trading_balance(key, secret)
        cap = subscriptions.balance_cap(db, bot.user_id, self.now())
        if cap is not None and equity > cap:
            equity = cap  # a paid plan trades with at most its balance limit (8 Dec 2026)
        margin = equity * settings.bot_trend_margin_percent / 100
        risk_budget = equity * settings.bot_trend_risk_percent / 100
        # 8 Dec 2026, owner's choice: all open positions together use at most this share of equity as
        # margin; a new entry gets only the room left. Backtest (Jun 2024-Dec 2026, 0.25% risk): the
        # most ever used was 9.5%, so 20% is a safety limit that did not change any trade.
        total_limit = equity * settings.bot_trend_total_margin_percent / 100
        used_margin = sum(t.margin or 0 for t in tracked) if total_limit > 0 else 0.

        def skip(symbol, reason, message, **details):
            snapshot = dict(symbol=symbol, side=readings[symbol].entry_side, **readings[symbol].to_dict())
            entry_decision(db, bot.user_id, "signal_skipped", reason, f"{spec.label} {symbol}: {message}", snapshot,
                           strategy=spec.strategy, exit_policy="trend_breakeven_flip", **details)

        # 10 Dec, owner's choice: live re-entered a coin on the candle its +2% exit or stop happened in
        # (STRK 3 Dec, XMR 5 Dec: -1R on every account); every backtest skipped that candle. Backtest
        # (80 coins, Jun 2024-Dec 2026, 4h 4+4 + 1h 1+1): skipping it 587R vs 636R in total, but max drawdown
        # 33R vs 65R (0.10% slippage: 35R vs 93R) and Jul-Dec 2026 113R vs 58R. Checked before slots and
        # the BTC allowance, so a skipped signal takes neither.
        exited = self.exited_this_candle(db, bot.user_id, spec, entries, readings) if settings.bot_trend_skip_exit_candle else []
        if exited:
            for symbol in exited:
                skip(symbol, "exited_this_candle", "this strategy's trade on this coin closed during the "
                     "signal candle, so the signal waits for the next candle.")
            entries = [s for s in entries if s not in exited]
            db.commit()
            if not entries:
                return None

        # 7 Dec, owner's choice: whole days passed with no entry while BTC stayed under its EMA50. Backtest
        # (80 coins, Jun 2024-Dec 2026): one position against BTC allowed cut days without an entry from
        # 116 to 61 of 919, same drawdown (22.6R vs 22.7R), total 164R vs 172R.
        # Each pool (4h, 1h) has its own allowance, as in the backtest.
        pool = {s.strategy for s in ALL_SPECS if s.pool == spec.pool}
        allowed = against_allowance(market)
        against_room = (allowed - sum(
            1 for t in tracked if trend.strategy_of(t) in pool and (t.signal or {}).get("against_market"))) if market else 0

        def against(symbol):
            return bool(market) and readings[symbol].entry_side != market["side"]

        def skip_against(symbol):
            skip(symbol, "against_market", f"BTC closed {'above' if market['side'] == 'Buy' else 'below'} its "
                 f"EMA{market['period']} ({market['close']:g} vs {market['ema']:.6g}), so only "
                 f"{'long' if market['side'] == 'Buy' else 'short'} entries are taken"
                 + (f" beyond the {allowed} allowed against it." if allowed else "."), market=market)

        if market and against_room <= 0:  # skipped up front, so they take no slot and are never retried
            for symbol in [s for s in entries if against(s)]:
                skip_against(symbol)
            entries = [s for s in entries if not against(s)]
            db.commit()
        for n, symbol in enumerate(entries):
            if self.protection_pending(tracked):
                waiting = entries[n:]
                if not final:
                    return waiting
                for left in waiting:
                    skip(left, "protection_pending", "the stop of a position opened just before was not "
                         "confirmed on the exchange before the entry window closed.")
                return None
            if against(symbol) and against_room <= 0:
                skip_against(symbol)
                continue
            if slots <= 0:
                skip(symbol, "slots_full", f"all {spec.max_positions} {spec.label.lower()} slots are in use.",
                     slot_limit=spec.max_positions)
                continue
            if symbol in held:
                skip(symbol, "symbol_reserved", "a position or pending entry on this coin already exists.")
                continue
            retry_at = self.rejected_until.get((bot.user_id, symbol), 0)
            if retry_at > self.now_ms():
                skip(symbol, "recently_rejected", "the exchange rejected the last entry.", retry_at_ms=retry_at)
                continue
            if margin <= 0 or available <= 0:
                skip(symbol, "no_available_margin", "no available margin.", equity=equity, available=available)
                continue
            size_margin = min(margin, available)
            if total_limit > 0:
                if used_margin >= total_limit:
                    skip(symbol, "margin_limit", f"open positions already use {used_margin:.2f} margin, the "
                         f"{settings.bot_trend_total_margin_percent:g}% total limit ({total_limit:.2f}).",
                         used_margin=used_margin, margin_limit=total_limit)
                    continue
                size_margin = min(size_margin, total_limit - used_margin)
            try:
                trade = self.open_trend_one(db, bot, connection, key, secret, symbol, readings[symbol],
                                            size_margin, risk_budget, equity, skip, spec=spec)
            except ExchangeError as error:
                skip(symbol, "exchange_error", error.message, exchange_code=error.code)
                if error.status == 400 and settings.bot_reject_cooldown_minutes > 0:
                    self.rejected_until[(bot.user_id, symbol)] = self.now_ms() + settings.bot_reject_cooldown_minutes * 60_000
                db.commit()
                continue
            if trade is None:
                continue
            if against(symbol):
                trade.signal = {**trade.signal, "against_market": market}
                against_room -= 1
            tracked.append(trade)
            slots -= 1
            used_margin += trade.margin or 0
            available -= trade.margin + trade.qty * trade.entry_price * trade.signal["taker_fee_rate"]
            held.add(symbol)
            db.commit()
            self.notify(db, bot.user_id, self.tg.opened_text(trade), trade_id=trade.id)
            db.commit()

    def exited_this_candle(self, db, user_id: int, spec, entries, readings) -> list[str]:
        """Coins among entries whose trade of this strategy closed at or after the start of their signal candle."""
        if not entries:
            return []
        since = datetime.fromtimestamp(min(readings[s].start for s in entries) / 1000, timezone.utc)
        rows = db.scalars(select(BotTrade).where(
            BotTrade.user_id == user_id, BotTrade.exchange_name == self.venue_name, BotTrade.status == "closed",
            BotTrade.symbol.in_(entries), BotTrade.closed_at >= since)).all()
        out = []
        for trade in rows:
            closed = aware(getattr(trade, "closed_at", None))
            if (getattr(trade, "status", None) == "closed" and closed is not None and trade.symbol in entries
                    and trend.strategy_of(trade) == spec.strategy
                    and closed.timestamp() * 1000 >= readings[trade.symbol].start and trade.symbol not in out):
                out.append(trade.symbol)
        return out

    def open_trend_one(self, db, bot, connection, key, secret, symbol, reading, margin, risk_budget, equity,
                       skip, leverage_limit=None, spec: FourHour = TREND) -> BotTrade | None:
        rules = self.instrument_rules.get(symbol)
        side = reading.entry_side
        if rules is None:
            skip(symbol, "missing_instrument_rules", "instrument rules unavailable.")
            return None
        maximum = (self.client.leverage_limit(key, secret, symbol, side)
                   if self.venue_name == "BingX" else rules["max_leverage"])
        leverage = min(settings.bot_trend_leverage, maximum or settings.bot_trend_leverage)
        if leverage_limit is not None:
            leverage = min(leverage, leverage_limit)
        fee_rate = self.client.taker_fee_rate(key, secret, symbol)
        price = reading.close
        planned = trend.plan(side, price, reading.atr, fee_rate)
        stop_loss = bybit.away_from(price, planned["stop"], rules["tick"])
        if stop_loss <= 0:
            skip(symbol, "invalid_exit_price", "the ATR stop is not a valid price.", stop_loss=stop_loss)
            return None
        unit_risk = strategy.stop_loss_cost(price, stop_loss, fee_rate, settings.bot_risk_slippage_percent)
        max_notional = margin / (1 / leverage + fee_rate)
        capacity_qty = rules["max_market_qty"]
        if self.venue_name == "BingX":
            self.client.prepare_leverage(key, secret, symbol, leverage, side)
            available_qty, available_value = self.client.entry_capacity(key, secret, symbol, side, leverage)
            capacity_qty = min(capacity_qty, available_qty)
            max_notional = min(max_notional, available_value)
        qty = bybit.floor_to_step(min(max_notional / price, capacity_qty, risk_budget / unit_risk), rules["qty_step"])
        if qty <= 0 or qty < rules["min_qty"] or qty * price < rules["min_notional"]:
            skip(symbol, "below_order_minimum", "quantity is below the exchange minimum.",
                 qty=qty, min_qty=rules["min_qty"], notional=qty * price, min_notional=rules["min_notional"])
            return None
        link_id = f"sm7x-{bot.user_id}-{secrets.token_hex(6)}"
        try:
            if self.venue_name != "BingX":
                self.client.set_leverage(key, secret, symbol, leverage)
            order_id = self.client.open_market(key, secret, symbol, side, bybit.format_step(qty, rules["qty_step"]),
                                               "", bybit.format_step(stop_loss, rules["tick"]), link_id)
        except ExchangeError as error:
            hint = re.search(r"leverage to (\d+(?:\.\d+)?) or below", error.message, re.I)
            if error.code != 110090 or leverage_limit is not None or not hint or not 1 <= float(hint.group(1)) < leverage:
                raise
            return self.open_trend_one(db, bot, connection, key, secret, symbol, reading, margin, risk_budget,
                                       equity, skip, float(hint.group(1)), spec)
        trade = BotTrade(
            user_id=bot.user_id, exchange_name=connection.exchange_name, network=self.site(),
            symbol=symbol, side=side, qty=qty, leverage=leverage, margin=qty * price / leverage,
            entry_price=price, take_profit=0.0, stop_loss=stop_loss, status="open",
            order_id=order_id, order_link_id=link_id, opened_at=self.now(),
            signal={"strategy": spec.strategy, "symbol": symbol, "side": side, "price": price,
                    "atr": reading.atr, "reading": reading.to_dict(), "taker_fee_rate": fee_rate,
                    "risk": {"budget_usdt": risk_budget, "estimated_loss_usdt": qty * unit_risk,
                             "slippage_percent": settings.bot_risk_slippage_percent},
                    "sizing": {"equity": equity, "margin_limit": margin, "leverage": leverage,
                               "risk_percent": settings.bot_trend_risk_percent,
                               "margin_percent": settings.bot_trend_margin_percent},
                    "instrument": {"tick": rules["tick"], "qty_step": rules["qty_step"]},
                    "trend": {**planned, "stop": stop_loss, "armed": False, "fill": price}},
        )
        db.add(trade)
        db.commit()  # keep the accepted order recoverable if a later read fails
        for position in self.client.open_positions(key, secret):
            if position["symbol"] == symbol and position["side"] == side and position["size"] > 0:
                self.sync_trend_fill(trade, position)
                self.verify_stop(db, trade, position, key, secret)
        self.capture_entry_fees(db, key, secret, trade)
        db.flush()
        record(db, bot.user_id, "trade_opened",
               f"{spec.label}: opened {'long' if side == 'Buy' else 'short'} {symbol} at {trade.entry_price:g} "
               f"(stop {stop_loss:g}, breakeven after {trade.signal['trend']['one_r']:g}).",
               trade_id=trade.id, order_id=order_id, qty=trade.qty, leverage=leverage, margin=trade.margin,
               stop_loss=stop_loss, strategy=spec.strategy, reading=reading.to_dict())
        return trade

    def sync_trend_fill(self, trade, position) -> None:
        """Re-anchor +1R and breakeven on the exchange's fill. The exchange stop stays where it was placed."""
        fill = position.get("entry_price") or 0
        state = (trade.signal or {}).get("trend") or {}
        if state.get("half_done"):
            return  # after a half close the position is smaller than the entry; qty stays the entry size for settlement
        if self.venue_name == "Bybit" and position.get("size"):
            trade.qty = position["size"]
        elif position.get("size") != trade.qty:
            fill = trade.entry_price  # another fill shares the account position: keep our order's price
        if fill <= 0 or state.get("fill") == fill or state.get("armed"):
            return
        trade.entry_price = fill
        trade.margin = fill * trade.qty / trade.leverage
        replanned = trend.plan(trade.side, fill, trade.signal["atr"], trade.signal["taker_fee_rate"])
        trade.signal = {**trade.signal, "trend": {**state, "one_r": replanned["one_r"],
                                                  "breakeven": replanned["breakeven"], "fill": fill}}

    def manage_trend(self, db, bot, key, secret, trade, position) -> None:
        trade.close_checks = 0
        if trade.status == "closing":
            close_id = (trade.signal or {}).get("close_order_id")
            if close_id:
                state = self.client.order_state(key, secret, trade.symbol, close_id)
                if state and state["status"] in ("Rejected", "Cancelled", "PartiallyFilledCanceled"):
                    self.close_trend(db, bot, key, secret, trade, position, trade.exit_reason or "trend_flip")
            return
        self.sync_trend_fill(trade, position)
        if bot.status == "stopping" and bot.close_positions:
            self.close_trend(db, bot, key, secret, trade, position, "stopped")
            return
        state = trade.signal["trend"]
        target = settings.bot_trend_take_profit_percent
        if trend.profit_target_due(state, trade.side, trade.entry_price, position.get("mark_price"), target):
            # The whole remaining quantity must clear the target on average, not just the best level:
            # a thin book can fill a market close well past the top (INIT, OP: 0.5-0.8% at 5k USDT).
            size = position["size"] if self.venue_name == "Bybit" else min(trade.qty, position["size"])
            vwap = self.trend_close_vwap(trade, size)
            if vwap is not None and trend.profit_target_due(state, trade.side, trade.entry_price, vwap, target):
                trade.signal = {**trade.signal, "trend": {**state, "target_vwap": vwap}}
                self.close_trend(db, bot, key, secret, trade, position, "profit_target")
                return
            self.note_book_behind(db, bot, trade, position, vwap, "target")
        percent = settings.bot_trend_half_profit_percent
        if trend.half_profit_due(state, trade.side, position.get("mark_price"), percent):
            book = self.trend_close_price(trade)
            if book is not None and trend.half_profit_due(state, trade.side, book, percent):
                self.close_trend_half(db, bot, key, secret, trade, position, book)
                return  # the next cycle reads the reduced position
            self.note_book_behind(db, bot, trade, position, book, "half")
        elif self.trend_rest_due(trade, position):
            book = self.trend_close_price(trade)
            if book is not None and self.trend_rest_due(trade, position, book):
                self.close_trend(db, bot, key, secret, trade, position, "rest_profit")
                return
            self.note_book_behind(db, bot, trade, position, book, "rest")
        self.lock_half_rest(db, bot, trade)
        state = trade.signal["trend"]
        updated, close = trend.breakeven_step(state, trade.side, position.get("mark_price"))
        if updated is not state:
            trade.signal = {**trade.signal, "trend": updated}
            record(db, bot.user_id, "trend_breakeven_armed",
                   f"{four_hour_label(trade)} {trade.symbol}: +1R reached; closes if price returns to {updated['breakeven']:g}.",
                   trade_id=trade.id, mark=position.get("mark_price"), breakeven=updated["breakeven"])
        if not close and updated.get("armed"):
            # A market close fills at the order book, which can sit past the mark when price drops fast
            # (BTWUSDT 1 Dec: mark hit the level, the bid was 0.5-0.8% lower). Watch the book too.
            book = self.trend_close_price(trade)
            if book is not None:
                _, close = trend.breakeven_step(updated, trade.side, book)
        if close:
            self.close_trend(db, bot, key, secret, trade, position, "breakeven_stop")

    def lock_half_rest(self, db, bot, trade) -> None:
        """Move an already-protected rest to BOT_TREND_HALF_LOCK_PERCENT in profit (trades whose half
        was booked before the setting, or before it changed)."""
        state = trade.signal["trend"]
        lock = settings.bot_trend_half_lock_percent
        if lock <= 0 or state.get("armed_by") != "half" or state.get("lock_percent") == lock:
            return
        level = trend.locked_breakeven(state, trade.side, trade.entry_price, lock)
        trade.signal = {**trade.signal, "trend": {**state, "breakeven": level, "lock_percent": lock}}
        record(db, bot.user_id, "trend_breakeven_armed",
               f"{four_hour_label(trade)} {trade.symbol}: rest locked at +{lock:g}%; it closes if price returns to {level:g}.",
               trade_id=trade.id, breakeven=level, reason="half_lock")

    def trend_close_price(self, trade) -> float | None:
        """The order-book price a market close would get now: the bid for a long, the ask for a short.
        A demo exchange's book can sit away from its mark price (WEEX demo CCUSDT traded at 0.0723
        while its mark fell to 0.0701), so profit exits are confirmed on this price before they are sent."""
        try:
            quote = self.client.entry_quote(trade.symbol)
            price = float(quote["bid"] if trade.side == "Buy" else quote["ask"])
        except ExchangeError as error:
            log.warning("Order book for %s trend exit unavailable: %s", trade.symbol, error.message)
            return None
        except (KeyError, TypeError, ValueError):
            return None
        return price if math.isfinite(price) and price > 0 else None

    def trend_close_vwap(self, trade, qty) -> float | None:
        """Average price a market close of `qty` would get from the visible book (bids for a long,
        asks for a short). None when the book cannot be read or is too thin for the whole qty."""
        try:
            quote = self.client.entry_quote(trade.symbol, with_depth=True)
            levels = quote["depth"]["bids" if trade.side == "Buy" else "asks"]
        except ExchangeError as error:
            log.warning("Order book depth for %s trend exit unavailable: %s", trade.symbol, error.message)
            return None
        except (KeyError, TypeError):
            return None
        return trend.book_vwap(levels, qty)

    def note_book_behind(self, db, bot, trade, position, book, kind) -> None:
        """Say once per trade and exit why a profit exit due on the mark price was held back."""
        state = trade.signal["trend"]
        flag = f"{kind}_waiting_for_book"
        if state.get(flag):
            return
        trade.signal = {**trade.signal, "trend": {**state, flag: True}}
        what = {"half": "half profit", "rest": "closing the rest in profit", "target": "the profit target"}[kind]
        if kind == "target":
            where = (f"the full quantity would fill at about {book:g} on average" if book is not None
                     else "the order book could not be read or is too thin for the full quantity")
        else:
            where = (f"the order book would close at {book:g}" if book is not None
                     else "the order book could not be read")
        record(db, bot.user_id, "trend_exit_waiting",
               f"{four_hour_label(trade)} {trade.symbol}: {what} is due on the mark price ({position.get('mark_price'):g}), "
               f"but {where}. Waiting until the order book is in profit too.",
               trade_id=trade.id, part=kind, mark=position.get("mark_price"), book=book, strategy=trend.strategy_of(trade))

    def close_trend_half(self, db, bot, key, secret, trade, position, book=None) -> None:
        """Book half the position at +BOT_TREND_HALF_PROFIT_PERCENT. The rest keeps its exits."""
        rules = self.instrument_rules.get(trade.symbol) or (trade.signal or {}).get("instrument") or {}
        step = rules.get("qty_step") or 0.001
        size = position["size"] if self.venue_name == "Bybit" else min(trade.qty, position["size"])
        half = bybit.floor_to_step(size / 2, step)
        mark = book or position.get("mark_price")
        percent = settings.bot_trend_half_profit_percent
        state = {**trade.signal["trend"], "half_done": True, "half_percent": percent,
                 "half_mark": position.get("mark_price"), "half_book": book, "half_at": self.now().isoformat()}
        if half <= 0 or half < rules.get("min_qty", 0) or half * mark < rules.get("min_notional", 0):
            trade.signal = {**trade.signal, "trend": {**state, "half_skipped": "below_order_minimum"}}
            record(db, bot.user_id, "trend_half_skipped",
                   f"{four_hour_label(trade)} {trade.symbol}: +{percent:g}% reached but half the position is below the exchange minimum.",
                   trade_id=trade.id, qty=half, mark=mark)
            return
        order_id = self.client.close_market(key, secret, trade.symbol, trade.side, bybit.format_step(half, step),
                                            f"sm7x-h-{secrets.token_hex(8)}")
        protect = settings.bot_trend_breakeven_on_half
        lock = settings.bot_trend_half_lock_percent
        if protect and lock > 0:
            state = {**state, "breakeven": trend.locked_breakeven(state, trade.side, trade.entry_price, lock),
                     "lock_percent": lock}
        trade.signal = {**trade.signal, "trend": {**state, "half_qty": half, "half_order_id": order_id,
                                                  **({"armed": True, "armed_by": "half"} if protect else {})}}
        if protect:
            record(db, bot.user_id, "trend_breakeven_armed",
                   f"{four_hour_label(trade)} {trade.symbol}: half booked; the rest closes if price returns to "
                   f"{state['breakeven']:g}.", trade_id=trade.id, breakeven=state["breakeven"], reason="half_booked")
        sign = 1 if trade.side == "Buy" else -1
        booked = sign * (mark - trade.entry_price) * half
        record(db, bot.user_id, "trend_half_closed",
               f"{four_hour_label(trade)} {trade.symbol}: +{percent:g}% reached, closed half ({half:g}) near {mark:g} "
               f"(about {booked:+.2f} USDT before fees). The rest follows the trend.",
               trade_id=trade.id, qty=half, mark=mark, order_id=order_id, strategy=trend.strategy_of(trade))
        db.commit()
        self.notify(db, bot.user_id,
                    f"SM7X booked part of {trade.symbol} on {self.venue_name}\n"
                    f"Closed {half:g} near {mark:g} (~{booked:+,.2f} USDT before fees).\n"
                    f"The rest stays open and is managed automatically.",
                    trade_id=trade.id)

    def trend_rest_due(self, trade, position, price=None) -> bool:
        """After a half close and BOT_TREND_REST_CLOSE_MINUTES: close the rest once it is net positive
        at `price` (the order-book close price), or at the mark price when none is given."""
        state = (trade.signal or {}).get("trend") or {}
        minutes = settings.bot_trend_rest_close_minutes
        half_at = state.get("half_at") or state.get("half_booked_at")
        mark = price or position.get("mark_price")
        if minutes <= 0 or not state.get("half_done") or state.get("half_skipped") or not half_at or not mark:
            return False
        half_at = datetime.fromisoformat(half_at)
        half_at = half_at if half_at.tzinfo else half_at.replace(tzinfo=timezone.utc)
        if (self.now() - half_at).total_seconds() < minutes * 60:
            return False
        entry_fees = (trade.signal or {}).get("entry_fees") or {}
        total = (sum(v for c, v in (entry_fees.get("totals") or {}).items() if c in ("USDT", "VST"))
                 if entry_fees.get("complete") else None)
        size = position["size"] if self.venue_name == "Bybit" else min(trade.qty, position["size"])
        net = trend.rest_net_profit(trade.side, trade.entry_price, mark, size, trade.qty,
                                    (trade.signal or {}).get("taker_fee_rate") or 0, total)
        return net > 0

    def book_trend_half(self, key, secret, trade) -> None:
        """Record the realized result of a trend half close from its exchange fills, so the
        booked profit shows before the rest of the position closes. The trade's final P&L
        still covers the whole position; reports split it by booking time (app/bot/statistics.py)."""
        state = (trade.signal or {}).get("trend") or {}
        if not state.get("half_order_id") or state.get("half_pnl") is not None:
            return
        try:
            fills = self.client.order_executions(key, secret, trade.symbol, state["half_order_id"])
        except ExchangeError as error:
            log.warning("Half-close fills for trade %s unavailable: %s", trade.id, error.message)
            return
        qty = sum(f["qty"] for f in fills or [])
        if (not fills or qty < state.get("half_qty", 0) * (1 - 1e-8)
                or any(f["fee_currency"] not in ("USDT", "VST") for f in fills)):
            return  # not filled or not reported yet: the next cycle retries
        exit_price = sum(f["qty"] * f["price"] for f in fills) / qty
        entry_fees = (trade.signal or {}).get("entry_fees") or {}
        if entry_fees.get("complete"):
            entry_fee = sum(v for c, v in (entry_fees.get("totals") or {}).items() if c in ("USDT", "VST"))
        else:
            entry_fee = ((trade.signal or {}).get("taker_fee_rate") or 0) * trade.entry_price * trade.qty
        sign = 1 if trade.side == "Buy" else -1
        pnl = (sign * (exit_price - trade.entry_price) * qty - sum(f["fee"] for f in fills)
               - entry_fee * qty / trade.qty)
        booked = datetime.fromtimestamp(max(int(f["time"]) for f in fills) / 1000, timezone.utc)
        trade.signal = {**trade.signal, "trend": {**state, "half_pnl": round(pnl, 4),
                                                  "half_exit_price": exit_price,
                                                  "half_booked_at": booked.isoformat()}}

    def close_trend(self, db, bot, key, secret, trade, position, reason) -> None:
        rules = self.instrument_rules.get(trade.symbol) or (trade.signal or {}).get("instrument") or {}
        qty = position["size"] if self.venue_name == "Bybit" else min(trade.qty, position["size"])
        close_id = self.client.close_market(key, secret, trade.symbol, trade.side,
                                            bybit.format_step(qty, rules.get("qty_step") or 0.001),
                                            f"sm7x-c-{secrets.token_hex(8)}")
        if self.venue_name != "Bybit":
            trade.signal = {**trade.signal, "close_order_id": close_id}
        trade.status, trade.exit_reason = "closing", reason
        record(db, bot.user_id, "trade_closing", f"{four_hour_label(trade)}: closing {trade.symbol} ({reason.replace('_', ' ')}).",
               trade_id=trade.id, strategy=trend.strategy_of(trade), mark=position.get("mark_price"))

    def close_if_isolated(self, db, bot, key, secret, trade, position) -> bool:
        """Close a BingX position that sits on isolated margin when the bot trades cross.

        DOGE (6 Dec) opened isolated at 15x and BingX liquidated it at about 6.6% against it,
        before the 3 ATR stop. On isolated margin the stop no longer bounds the loss, so the
        position is closed at once. True when a close was sent.
        """
        if settings.bot_margin_mode != "cross" or not position.get("isolated"):
            return False
        rules = self.instrument_rules.get(trade.symbol) or (trade.signal or {}).get("instrument") or {}
        try:
            close_id = self.client.close_market(key, secret, trade.symbol, trade.side,
                                                bybit.format_step(min(trade.qty, position["size"]),
                                                                  rules.get("qty_step") or 0.001),
                                                f"sm7x-c-{secrets.token_hex(8)}")
        except ExchangeError as error:
            if (trade.signal or {}).get("isolated_error") != error.message:
                trade.signal = {**trade.signal, "isolated_error": error.message}
                record(db, bot.user_id, "isolated_close_failed",
                       f"{trade.symbol}: on isolated margin, close failed: {error.message}", "warning",
                       trade_id=trade.id)
            return False
        trade.signal = {**trade.signal, "close_order_id": close_id}
        trade.status, trade.exit_reason = "closing", "isolated_margin"
        record(db, bot.user_id, "trade_closing",
               f"{trade.symbol}: BingX holds it on isolated margin instead of cross, where it can be liquidated "
               f"before its stop; closing it.", "warning", trade_id=trade.id, mark=position.get("mark_price"))
        return True

    # ---- managing open trades -----------------------------------------------------
    def end_if_plan_expired(self, db, bot: Bot) -> None:
        """When the user's plan has ended: no new trades, and close open positions now."""
        if subscriptions.active(db, bot.user_id, self.now()) is not None:
            return
        bot.status, bot.close_positions = "stopping", True
        message = f"Plan ended: the bot on {self.venue_name} stopped and is closing its open positions."
        record(db, bot.user_id, "plan_expired", message, "warning")
        self.notify(db, bot.user_id, f"SM7X {message}\nChoose a plan on the Exchanges page to start it again.")

    def manage(self, db, bot: Bot) -> None:
        trades = db.scalars(select(BotTrade).where(BotTrade.user_id == bot.user_id, BotTrade.exchange_name == self.venue_name, BotTrade.status.in_(TRACKED))).all()
        if not trades:
            if bot.status == "stopping":
                bot.status, bot.stopped_at, bot.close_positions = "stopped", self.now(), False
                record(db, bot.user_id, "bot_stopped", "Bot stopped: no positions left open.")
            return
        _, key, secret = self.keys(db, bot.user_id)
        positions = {(p["symbol"], p["side"]): p for p in self.client.open_positions(key, secret)}
        for trade in trades:
            if trade.status == "pending":
                if self.venue_name == "BingX":
                    self.guard(db, bot, self.manage_pending, db, bot, key, secret, trade)
                else:
                    self.manage_pending(db, bot, key, secret, trade)
                continue
            self.capture_entry_fees(db, key, secret, trade)
            position = positions.get((trade.symbol, trade.side))
            if position and self.venue_name == "BingX" and trade.status == "open":
                if self.close_if_isolated(db, bot, key, secret, trade, position):
                    continue
                self.verify_stop(db, trade, position, key, secret)
                if trade.status == "closing":
                    continue
            if trend.is_trend(trade):
                self.book_trend_half(key, secret, trade)
                if position and position["size"] > 0:
                    self.manage_trend(db, bot, key, secret, trade, position)
                else:
                    self.finish(db, bot, trade, key, secret)
                continue
            if position and position["side"] == trade.side and position["size"] > 0:
                trade.close_checks = 0
                retry_reason = None
                if trade.status == "closing" and (trade.signal or {}).get("close_order_id"):
                    state = self.client.order_state(key, secret, trade.symbol, trade.signal["close_order_id"])
                    if state and state["status"] in ("Rejected", "Cancelled", "PartiallyFilledCanceled"):
                        retry_reason = trade.exit_reason
                        trade.status = "open"
                if trade.status != "open":
                    continue
                held = (self.now() - aware(trade.opened_at)).total_seconds() / 60
                reason = retry_reason
                if bot.status == "stopping" and bot.close_positions:
                    reason = "stopped"
                elif not reason and self.venue_name != "Bybit" and self.worker_trail(trade, position["mark_price"]):
                    reason = "trailing_stop"
                elif not reason and settings.bot_max_hold_minutes > 0 and held >= settings.bot_max_hold_minutes:
                    net = self.net_open_profit(trade, position)
                    if settings.bot_hold_while_in_profit and net is not None and net > 0:
                        # In profit after both fees: let the trailing stop / TP close it.
                        if not (trade.signal or {}).get("hold_extended"):
                            trade.signal = {**(trade.signal or {}), "hold_extended": self.now().isoformat()}
                            record(db, bot.user_id, "hold_extended",
                                   f"{trade.symbol}: {settings.bot_max_hold_minutes}-minute limit reached in profit "
                                   f"({net:+.2f} USDT after fees); trailing stop keeps managing it.",
                                   trade_id=trade.id, net_pnl=round(net, 4))
                    else:
                        reason = "time_limit"
                if reason:
                    rules = self.instrument_rules.get(trade.symbol) or (trade.signal or {}).get("instrument") or {}
                    step = rules.get("qty_step") or 0.001
                    qty = position["size"] if self.venue_name == "Bybit" else min(trade.qty, position["size"])
                    close_args = (key, secret, trade.symbol, trade.side, bybit.format_step(qty, step),
                                  f"sm7x-c-{secrets.token_hex(8)}")
                    if self.venue_name == "BingX" and reason == "trailing_stop":
                        close_id = self.close_with_quote(db, trade, position["mark_price"], close_args)
                    else:
                        close_id = self.client.close_market(*close_args)
                    if self.venue_name != "Bybit":
                        trade.signal = {**trade.signal, "close_order_id": close_id}
                    trade.status, trade.exit_reason = "closing", reason
                    detail = f"{settings.bot_max_hold_minutes}-minute limit reached" if reason == "time_limit" else reason.replace("_", " ")
                    record(db, bot.user_id, "trade_closing",
                           f"Closing {trade.symbol}: {detail}.",
                           trade_id=trade.id)
                else:
                    rules = self.instrument_rules.get(trade.symbol) or (trade.signal or {}).get("instrument")
                    self.sync_fill_target(db, bot, key, secret, trade, position, rules)
                    if rules:
                        trailing = self.add_trailing_stop(db, bot, key, secret, trade, rules)
                        if trailing:
                            trade.signal = {**trade.signal, "trailing": trailing}
                            self.release_profit_cap(db, bot, key, secret, trade)
                            if self.venue_name == "Bybit":
                                self.step_take_profit(db, bot, key, secret, trade, position, rules)
                continue
            self.finish(db, bot, trade, key, secret)

    def close_with_quote(self, db, trade, mark, close_args):
        # Sample depth concurrently so an unavailable quote cannot delay sending the exit.
        trigger = trade.signal["trailing"]["trigger"]
        sample = {"decision_ms": self.now_ms(), "mark": mark, "trigger": trigger}
        with ThreadPoolExecutor(max_workers=1) as pool:
            quote = pool.submit(self.client.entry_quote, trade.symbol)
            sample["submit_ms"] = self.now_ms()
            order_id = self.client.close_market(*close_args)
            sample["ack_ms"] = self.now_ms()
            trade.status, trade.exit_reason = "closing", "trailing_stop"
            trade.signal = {**trade.signal, "close_order_id": order_id, "exit_observation": dict(sample)}
            db.commit()
            try:
                sample["book"] = quote.result()
            except Exception:
                log.warning("Exit book snapshot unavailable for %s", trade.symbol)
        trade.signal = {**trade.signal, "exit_observation": sample}
        return order_id

    @staticmethod
    def worker_trail(trade, mark):
        config = (trade.signal or {}).get("trailing") or {}
        if config.get("managed_by") != "worker" or not mark or mark <= 0:
            return False
        direction = 1 if trade.side == "Buy" else -1
        def advance(state):
            best = state.get("best")
            if best is None and direction * (mark - state["active_price"]) < 0:
                return state, False
            if best is None or direction * (mark - best) > 0:
                state = {**state, "best": mark, "trigger": mark - direction * state["distance"]}
            return state, direction * (mark - state["trigger"]) <= 0

        updated, close = advance(config)
        baseline = config.get("comparison")
        if baseline and "exit_mark" not in baseline:
            observed, crossed = advance(baseline)
            if crossed:
                observed = {**observed, "exit_mark": mark}
            if observed is not baseline:
                updated = {**updated, "comparison": observed}
        if updated is not config:
            trade.signal = {**trade.signal, "trailing": updated}
        return close

    def step_take_profit(self, db, bot, key, secret, trade: BotTrade, position: dict, rules: dict) -> None:
        """risk_reward_v2: once the trailing stop is live and the trade is net positive,
        move the fixed TP out one step whenever price is within a step of it, at most
        tp_trail_steps times. Afterwards the TP stays where it is."""
        signal = trade.signal or {}
        policy = signal.get("exit_policy") or {}
        fee, mark = signal.get("taker_fee_rate"), position.get("mark_price")
        if policy.get("version") != "risk_reward_v2" or fee is None or not mark or mark <= 0:
            return
        steps = signal.get("tp_steps", 0)
        if steps >= policy.get("tp_trail_steps", settings.bot_tp_trail_steps):
            return
        if "tp_step_risk" not in policy:
            policy = {**policy, "tp_step_risk": settings.bot_tp_step_risk}
        tick = rules["tick"]
        try:
            now = risk_exits.plan(trade.side, trade.entry_price, fee, tick, policy, steps)
            ahead = risk_exits.plan(trade.side, trade.entry_price, fee, tick, policy, steps + 1)
        except ValueError:
            return
        sign = 1 if trade.side == "Buy" else -1
        net = self.net_open_profit(trade, position)
        if sign * (mark - now["activation"]) < 0 or net is None or net <= 0:
            return  # trailing not live yet, or fees not covered
        if sign * (now["target"] - mark) > sign * (ahead["target"] - now["target"]):
            return  # price not yet within one step of the TP
        try:
            self.client.set_take_profit(key, secret, trade.symbol, bybit.format_step(ahead["target"], tick))
        except ExchangeError as error:
            record(db, bot.user_id, "tp_update_failed", f"{trade.symbol}: {error.message}", "warning", trade_id=trade.id)
            return
        previous = trade.take_profit
        trade.take_profit = ahead["target"]
        trade.signal = {**signal, "exit_policy": policy, "tp_steps": steps + 1, "tp_fill": trade.entry_price}
        limit = policy.get("tp_trail_steps", settings.bot_tp_trail_steps)
        record(db, bot.user_id, "tp_trailed",
               f"{trade.symbol}: TP moved {previous:g} -> {ahead['target']:g} (step {steps + 1}/{limit}).",
               trade_id=trade.id, previous=previous, target=ahead["target"], mark=mark, step=steps + 1)

    @staticmethod
    def net_open_profit(trade: BotTrade, position: dict) -> float | None:
        """Unrealised P&L after the entry fee and an exit taker fee at the mark price.
        None when the fee rate or prices are unknown, so the time limit still applies."""
        fee = (trade.signal or {}).get("taker_fee_rate")
        entry, mark, size = position.get("entry_price"), position.get("mark_price"), position.get("size")
        if fee is None or not entry or not mark or not size or entry <= 0 or mark <= 0 or size <= 0:
            return None
        sign = 1 if trade.side == "Buy" else -1
        return sign * (mark - entry) * size - fee * (entry + mark) * size

    def defer_settlement(self, trade, reason, **details):
        signal = trade.signal or {}
        previous = signal.get("settlement") or {}
        attempts = previous.get("attempts", 0) + 1
        delay = min(900, 15 * 2 ** min(attempts - 1, 6))
        if previous.get("funding_estimated"):
            delay = self.funding_retry_delay(trade)
        trade.signal = {**signal, "settlement": {
            **previous, **details, "waiting_for": reason, "attempts": attempts,
            "next_retry_at": int(self.clock()) + delay,
        }}

    def settle(self, trade, key, secret):
        end = aware(trade.closed_at) or self.now()
        try:
            result = self.client.trade_settlement(key, secret, trade.symbol, trade.side, trade.qty,
                                                  self.order_ref(trade), round(end.timestamp() * 1000),
                                                  opened_ms=round(aware(trade.opened_at).timestamp() * 1000))
        except ExchangeError:
            self.defer_settlement(trade, "exchange")
            return False
        if result is None:
            previous = (trade.signal or {}).get("settlement") or {}
            self.defer_settlement(trade, previous.get("waiting_for", "fills") if trade.exit_price else "fills")
            return False
        if result.get("qty") and not math.isclose(result["qty"], trade.qty):
            trade.qty = result["qty"]  # the exchange filled less than the bot asked for
        trade.exit_price = result["exit_price"]
        trade.closed_at = datetime.fromtimestamp(result["closed_ms"] / 1000, timezone.utc)
        if trade.exit_reason in (None, "closed_on_bybit", "closed_on_exchange"):
            trade.exit_reason = result["reason"] or self.exit_reason(trade)
        details = {k: result[k] for k in ("source", "exit_order_ids", "funding", "before_funding",
                                          "funding_estimated", "funding_events") if k in result}
        if details.get("funding_estimated"):
            details["next_retry_at"] = int(self.clock()) + self.funding_retry_delay(trade)
        if result["pnl"] is None:
            self.defer_settlement(trade, result["waiting_for"], **details)
            return False
        trade.pnl = result["pnl"]
        risk = (trade.signal or {}).get("risk", {})
        if risk.get("sizing_version") == "bingx_half_budget_v1":
            planned = risk["planned_loss_usdt"] * trade.qty / risk["planned_qty"]
            details.update(planned_loss_for_filled_qty=planned, actual_net_loss=max(0., -trade.pnl),
                           loss_above_plan_usdt=max(0., -trade.pnl - planned))
        trade.signal = {**(trade.signal or {}), "settlement": details}
        return True

    def funding_retry_delay(self, trade):
        # Late account records can supersede even an old estimate. Revisit older closes daily.
        return 3600 if self.now() - aware(trade.closed_at) < timedelta(days=7) else 86400

    def finish(self, db, bot: Bot, trade: BotTrade, key: str, secret: str) -> None:
        """The position is gone. Delayed records are retried separately from trading."""
        if not self.settle(trade, key, secret):
            trade.close_checks += 1
            if trade.exit_price is None and trade.close_checks < CLOSE_CHECKS:
                return
            trade.closed_at = aware(trade.closed_at) or self.now()
            trade.exit_reason = trade.exit_reason or exit_reasons.fallback(trade)
        trade.status = "closed"
        minutes = int((trade.closed_at - aware(trade.opened_at)).total_seconds() // 60)
        record(db, bot.user_id, "trade_closed",
               f"Closed {trade.symbol}: {'unknown' if trade.pnl is None else f'{trade.pnl:+.2f}'} USDT ({trade.exit_reason}).",
               trade_id=trade.id, pnl=trade.pnl, exit_price=trade.exit_price, minutes_held=minutes)
        db.flush()
        self.notify(db, bot.user_id, self.tg.closed_text(trade, minutes), trade_id=trade.id)

    @staticmethod
    def exit_reason(trade: BotTrade) -> str:
        return exit_reasons.infer(trade)

    # ---- daily summary ------------------------------------------------------------
    def daily_summary(self, db, bot: Bot) -> None:
        zone = ZoneInfo(settings.bot_timezone)
        today = self.now().astimezone(zone).date()
        if bot.last_summary_date is None:
            bot.last_summary_date = today.isoformat()
            return
        if bot.last_summary_date >= today.isoformat():
            return
        day = today - timedelta(days=1)
        start = datetime.combine(day, datetime.min.time(), zone).astimezone(timezone.utc)
        end = start + timedelta(days=1)
        stats = statistics.period_stats(db, bot.user_id, start, end, self.venue_name)
        closed, entries, pnl = stats["closed"], stats["trades"], stats["pnl"]
        bot.last_summary_date = today.isoformat()
        target = settings.bot_min_trades_per_day
        record(db, bot.user_id, "daily_summary",
               f"{day.isoformat()}: {closed} closed trade(s), {pnl:+.2f} USDT, {entries} new entr{'y' if entries == 1 else 'ies'}.",
               "warning" if 0 < target and entries < target else "info", day=day.isoformat(), trades=entries,
               closed=closed, wins=stats["wins"], losses=stats["losses"], pnl=pnl, target=target)
        self.notify(db, bot.user_id, self.tg.summary_text(day.isoformat(), closed, stats["wins"], stats["losses"], float(pnl),
                                                          self.venue_name, entries, target))

    # ---- Telegram -------------------------------------------------------------------
    def notify(self, db, user_id: int, text: str, **data) -> None:
        if not self.tg.configured():
            if self.telegram_problem != "not configured":
                self.telegram_problem = "not configured"
                record(db, None, "telegram_off", "Telegram alerts are off: TELEGRAM_BOT_TOKEN is not set.", "warning")
            return
        link = db.scalar(select(TelegramLink).where(TelegramLink.user_id == user_id, TelegramLink.chat_id.is_not(None)))
        if link is None:
            return
        text = telegram.with_account(text, db.scalar(select(User.name).where(User.id == user_id)))
        try:
            self.tg.send(link.chat_id, text)
            record(db, user_id, "telegram_sent", text.splitlines()[0], text=text, **data)
        except telegram.TelegramError as error:
            record(db, user_id, "telegram_failed", f"Telegram message not sent: {error}", "warning", text=text, **data)

    def poll_telegram(self, db) -> None:
        if not self.tg.configured():
            return
        if self.clock() < self.telegram_poll_after:
            return
        pending = db.scalar(select(TelegramLink.id).where(
            TelegramLink.link_code.is_not(None), TelegramLink.code_expires_at > self.now(),
        ).limit(1))
        if pending is None:
            self.telegram_poll_after = self.clock() + 5
            self.telegram_poll_failures = 0
            return
        try:
            updates = self.tg.updates(self.telegram_offset)
        except telegram.TelegramError as error:
            self.telegram_poll_failures += 1
            delay = min(300, 15 * 2 ** min(self.telegram_poll_failures - 1, 5))
            self.telegram_poll_after = self.clock() + delay
            if self.telegram_poll_failures == 1:
                record(db, None, "telegram_unavailable", f"Telegram polling unavailable: {error}. Retrying with backoff.", "warning")
            return
        if self.telegram_poll_failures:
            record(db, None, "telegram_recovered", "Telegram polling connection recovered.")
        self.telegram_poll_failures = 0
        self.telegram_poll_after = self.clock() + 15
        for update in updates:
            self.telegram_offset = max(self.telegram_offset, int(update.get("update_id", 0)) + 1)
            message = update.get("message") or {}
            text = str(message.get("text") or "").strip()
            chat = message.get("chat") or {}
            if not text.startswith("/start") or "id" not in chat:
                continue
            parts = text.split(maxsplit=1)
            code = parts[1].strip() if len(parts) > 1 else ""
            link = db.scalar(select(TelegramLink).where(TelegramLink.link_code == code)) if code else None
            if link is None or aware(link.code_expires_at) is None or aware(link.code_expires_at) < self.now():
                self.tg.send(str(chat["id"]), "This link has expired or was already used. In SM7X, open Bot and click Link Telegram to get a new one.")
                continue
            link.chat_id = str(chat["id"])
            link.telegram_username = (message.get("from") or {}).get("username")
            link.linked_at, link.link_code, link.code_expires_at = self.now(), None, None
            record(db, link.user_id, "telegram_linked", "Telegram linked for trade alerts.")
            self.tg.send(link.chat_id, "Linked. SM7X will send your trade alerts here: pair, price and profit or loss.")
