"""App settings, read from backend/.env (see .env.example)."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, env_file_encoding="utf-8", extra="ignore")

    app_name: str = "SM7X API"
    debug: bool = False
    database_url: str = "postgresql+psycopg://sm7x:sm7x_dev_password@localhost:5432/sm7x"
    cors_origins: str = "http://localhost:5173"

    # Login sessions
    session_days: int = 7
    # Must be true in production (HTTPS). False lets the cookie work on http://localhost.
    session_cookie_secure: bool = False

    # Exchanges
    # Encrypts saved exchange API keys (see app/crypto.py). Required to connect an exchange.
    exchange_encryption_key: str = ""
    # Bybit main site. Use https://api-testnet.bybit.com for testnet keys,
    # or https://api-demo.bybit.com for demo trading keys.
    bybit_base_url: str = "https://api.bybit.com"
    # Demo trading cannot query fee rates; this standard taker rate is used instead.
    bybit_demo_taker_fee: float = Field(default=0.00055, ge=0, lt=0.01)
    # Overview balance: False shows the Funding account (local/testing),
    # True shows the Unified Trading account (live).
    show_unified_trading_balance: bool = False

    # Bot (see app/bot). Every rule number can be changed here without new code.
    # Must be true before the bot will trade on Bybit's main site (real money).
    bot_live_trading: bool = False
    bot_timezone: Literal["UTC"] = "UTC"  # all daily reporting rolls over at 00:00 UTC
    bot_universe_size: int = 50  # top USDT perpetuals by 24h volume
    bot_max_positions: int = 2
    bot_margin_mode: Literal["cross", "isolated"] = "isolated"
    bot_sizing_mode: Literal["risk", "equity_margin"] = "risk"
    bot_margin_percent: float = 5.0  # maximum share of equity as margin per position
    bot_max_risk_usdt: float | None = Field(default=None, gt=0)
    bot_risk_percent: float = Field(default=0.05, gt=0, le=100)
    bot_risk_slippage_percent: float = Field(default=0.15, ge=0, lt=100)
    bot_leverage: int = 5
    bot_max_hold_minutes: int = Field(default=120, ge=0)  # 0 disables the time limit
    # Minutes a symbol is skipped for an account after the exchange rejects its entry order.
    bot_reject_cooldown_minutes: int = Field(default=60, ge=0)  # 0 retries on every signal
    # Minutes a coin is skipped by the main strategy after one of its trades hits the stop loss.
    bot_stop_cooldown_minutes: int = Field(default=0, ge=0)  # 0 = no pause
    bot_min_trades_per_day: int = 0  # daily target flagged in the summary; 0 = no target
    bot_trailing_profit: bool = True  # allow gains past the net-profit milestone
    # Experimental policies apply to new testnet / demo-trading positions; saved per trade.
    bot_exit_policy: Literal["legacy", "risk_reward_v1", "risk_reward_v2"] = "legacy"
    # risk_reward_v2 only: TP distance in R (net, after fees) and trailing distance caps.
    bot_demo_early_profit_trail: bool = False
    bot_demo_adaptive_stop: bool = False
    bot_demo_adaptive_reward: bool = False
    bot_reward_risk: float = Field(default=1.0, gt=0, le=5)
    bot_trail_atr: float = Field(default=0.5, gt=0, le=5)
    bot_trail_risk: float = Field(default=0.35, gt=0, le=2)
    # risk_reward_v2: after the trail is live and net P&L is positive, move the
    # fixed TP out this many times (0 = never), each step this many R.
    bot_tp_trail_steps: int = Field(default=3, ge=0, le=10)
    bot_tp_step_risk: float = Field(default=0.5, gt=0, le=5)
    # At the time limit, keep a position open while its net unrealised P&L (after
    # both fees) is positive; its trailing stop / TP then decide the exit.
    bot_hold_while_in_profit: bool = True
    # Skip a signal when its stop would sit further than this percent from entry
    # (e.g. a stop placed behind a thin-market wick). 0 turns the check off.
    bot_max_stop_percent: float = Field(default=2.5, ge=0, le=50)
    bot_net_take_profit_percent: float = 0.2  # percent of position notional after modeled costs
    bot_exit_cost_buffer_percent: float = 0.02  # allowance for slippage and funding, not a guarantee
    bot_trailing_lock_percent: float = 0.02  # estimated net at initial trailing stop
    bot_take_profit_atr: float = 1.5
    bot_stop_loss_atr: float = 1.0
    # Floors, so a win clearly beats the trading fees whatever the candle range is.
    bot_min_take_profit_percent: float = 0.6
    bot_min_stop_loss_percent: float = 0.4
    # Price that triggers take-profit and stop on Bybit: LastPrice, MarkPrice or IndexPrice.
    bot_trigger_price: str = "LastPrice"
    # Trailing stop held by Bybit: starts once a trade is this far in profit, then
    # follows the best price at this distance. 0 for the distance turns it off.
    bot_trailing_activate_percent: float = 0.0  # additional minimum; costs determine activation
    bot_trailing_distance_percent: float = 0.05
    bot_strategy: Literal["trend_cross", "trend_pullback", "perp_spot_reference"] = "trend_cross"
    bot_candle_minutes: int = 1  # signal candles: 1, 3, 5 or 15; scanned after each one closes
    # Experimental: N (e.g. 15) also requires the last closed N-minute EMA9/EMA21
    # trend and close to agree with the signal side. 0 turns the check off.
    bot_trend_confirm_minutes: int = Field(default=0, ge=0, le=240)
    # Experimental (testnet): "limit" enters with a GTC limit at the signal close
    # that is cancelled after one signal candle if it has not filled.
    bot_entry_order: Literal["market", "limit"] = "market"
    bot_poll_seconds: int = 5

    # Main strategy: skip perp-spot gaps wider than this % (0 = no limit). Gaps over 1.5% kept
    # losing on Demo because they persist; see reports/main-gap-check.md.
    bot_max_reference_gap_percent: float = Field(default=0.0, ge=0)
    # Main strategy: skip coins whose 24h volume is below this many USDT (0 = no minimum).
    bot_min_turnover_usdt: float = Field(default=0.0, ge=0)
    # Skip an entry whose size exceeds 1/N of the coin's 24h volume (0 disables). Scales with position size.
    bot_min_turnover_multiple: float = Field(default=0.0, ge=0)
    # false: the main strategy opens no new trades; its open positions are still managed to the end.
    bot_main_enabled: bool = True
    # Comma-separated exchanges (Bybit, BingX, WEEX) where the main strategy opens no new trades;
    # its open positions there are still managed to the end. The trend strategy is not affected.
    bot_main_paused_exchanges: str = ""

    # Second strategy (app/bot/trend.py): 4h Supertrend + EMA200 on 60 coins (trend.SYMBOLS). Runs beside
    # the main strategy with its own slots and sizing; the main strategy's limits do not apply.
    bot_trend_enabled: bool = False
    bot_trend_max_positions: int = Field(default=4, ge=0)
    bot_trend_risk_percent: float = Field(default=0.25, gt=0, le=100)  # stop loss cost, share of equity
    bot_trend_margin_percent: float = Field(default=5.0, gt=0, le=100)  # maximum margin per position
    # Margin of all open bot positions together on one exchange, share of equity; 0 = no total limit.
    # A new trend/breakout entry uses at most the room left under it (owner's choice, 8 Dec 2026).
    bot_trend_total_margin_percent: float = Field(default=0, ge=0, le=100)
    bot_trend_leverage: int = Field(default=15, ge=1)  # or the pair's maximum when that is lower
    # Third strategy (app/bot/donchian.py): 4h Donchian 55/20 breakout with its own slots. It uses the
    # trend risk, margin and leverage settings and the trend exits (stop, breakeven at +1R).
    bot_donchian_enabled: bool = False
    bot_donchian_max_positions: int = Field(default=4, ge=0)
    # Trade with the market (trend and breakout entries): a long only while BTC's last closed 4h candle
    # closes above its EMA of this many 4h candles, a short only while it closes below (0 = off).
    bot_market_filter_ema: int = Field(default=0, ge=0)
    # With the filter on, still allow this many open trend/breakout positions taken against BTC's side
    # (both strategies together, counted per account). 0 = none.
    bot_market_filter_against_max: int = Field(default=0, ge=0)
    # While BTC stalls (below its EMA: the last N closed 4h candles made no lower low than the N before;
    # above it: no higher high), allow this many against instead. N = stall_bars, 0 = off.
    bot_market_filter_stall_bars: int = Field(default=0, ge=0)
    bot_market_filter_stall_against_max: int = Field(default=0, ge=0)
    # 1h pool: trend and breakout on closed 1h candles, each with its own slots, the trend risk/margin/
    # leverage, stop (BOT_TREND_STOP_ATR x 1h ATR) and exits. Its against-BTC allowance is its own.
    bot_hourly_enabled: bool = False
    bot_hourly_trend_max_positions: int = Field(default=1, ge=0)
    bot_hourly_donchian_max_positions: int = Field(default=1, ge=0)
    # Momentum thrust on closed 1h candles (app/bot/thrust.py): its own slots in the 1h pool.
    bot_thrust_enabled: bool = False
    bot_thrust_max_positions: int = Field(default=1, ge=0)
    # true: a trend/breakout signal is skipped when the same strategy's trade on that coin closed at or
    # after the start of the signal candle (no re-entry on the candle the exit happened in), as in the backtests.
    bot_trend_skip_exit_candle: bool = False
    # Stop distance for trend/breakout entries, in 4h ATRs. Position size follows it, so the USDT
    # loss at the stop stays BOT_TREND_RISK_PERCENT of equity.
    bot_trend_stop_atr: float = Field(default=2.0, gt=0)
    # Close the whole trend/breakout position (or what is left of it) once price is this % in favour
    # from the fill, confirmed on the order book (0 = off).
    bot_trend_take_profit_percent: float = Field(default=0.0, ge=0)
    # Close half a trend position once price moves this % in favour (0 = off). Breakeven for the
    # rest still waits for +1R unless BOT_TREND_BREAKEVEN_ON_HALF is true.
    bot_trend_half_profit_percent: float = Field(default=0.0, ge=0)
    # true: once half is booked, the rest closes if price comes back to entry plus fees (its stop
    # moves to entry), so a trade with a booked half cannot end in a loss on the rest.
    bot_trend_breakeven_on_half: bool = False
    # With BOT_TREND_BREAKEVEN_ON_HALF: the rest closes at this % in profit from the fill instead of
    # entry plus fees, so slippage on its market close still leaves it above entry (0 = entry plus fees).
    bot_trend_half_lock_percent: float = Field(default=0.0, ge=0)
    # Minutes after a trend half close; from then on the rest closes once it is net positive after
    # entry and exit fees (0 disables). A rest in loss keeps the normal plan (stop, breakeven, trend exit).
    bot_trend_rest_close_minutes: float = Field(default=0.0, ge=0)

    # Telegram notifications. Create a bot with @BotFather and paste its token here.
    telegram_bot_token: str = ""

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    def main_enabled_on(self, exchange: str) -> bool:
        paused = {name.strip().lower() for name in self.bot_main_paused_exchanges.split(",") if name.strip()}
        return self.bot_main_enabled and exchange.lower() not in paused


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
