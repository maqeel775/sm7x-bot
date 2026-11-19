"""Review rejected Demo spot-reference entries using Bybit one-minute candles.

Run inside the Demo API or worker container with python -m app.bot.demo_gap_review.
Percentages measure price movement from the recorded quotes, not trading returns.
"""
from collections import defaultdict
from datetime import datetime, timezone

from sqlalchemy import text

from app.database import engine
from app.exchanges import bybit

MINUTE = 60_000
WINDOWS = (15, 30)


def candle_prices(category, symbol, minutes):
    """Fetch only needed time ranges, within the exchange's 1000-candle limit."""
    prices = {}
    pending = sorted(minutes)
    while pending:
        start = pending[0]
        end = min(pending[-1], start + 999 * MINUTE)
        rows = bybit._public("/v5/market/kline", dict(
            category=category, symbol=symbol, interval="1", start=start, end=end, limit=1000,
        ))["list"]
        prices.update({int(row[0]): tuple(map(float, row[2:5])) for row in rows})
        pending = [minute for minute in pending if minute > end]
    return prices


def review():
    if bybit._site() != "demo trading":
        raise RuntimeError("Use the Bybit Demo environment")
    with engine.connect() as conn:
        if conn.scalar(text("SELECT current_schema()")) != "sm7x_demo":
            raise RuntimeError("Expected the Demo database schema")
        rows = conn.execute(text("""
            SELECT created_at, data FROM bot_events
            WHERE created_at >= now() - interval '24 hours' AND kind = 'signal_skipped'
              AND message LIKE '%insufficient room%' AND data->>'target_limit' IS NOT NULL
            ORDER BY created_at, id
        """)).all()

    now = int(datetime.now(timezone.utc).timestamp() * 1000)
    samples = defaultdict(list)
    last_sample = {}
    for created, data in rows:
        signal = data["signal"]
        symbol, side = signal["symbol"], signal["side"]
        timestamp = int(created.timestamp() * 1000)
        # Keep one window per symbol to avoid counting consecutive scans as new trades.
        if symbol in last_sample and timestamp < last_sample[symbol] + max(WINDOWS) * MINUTE:
            continue
        last_sample[symbol] = timestamp
        samples[symbol].append((timestamp, side, signal["price"], data["target_limit"], data["target"]))

    print(f"Last 24h: {len(rows)} rejections, {sum(map(len, samples.values()))} non-overlapping observations")
    print("UTC | symbol | side | horizon | initial room | required move | perp move | spot move | target touched in full minutes")
    for symbol, observations in samples.items():
        due = []
        for timestamp, side, entry, spot, target in observations:
            for minutes in WINDOWS:
                # First 1m close at or after the horizon (less than 60s rounding).
                close_time = (timestamp + minutes * MINUTE + MINUTE - 1) // MINUTE * MINUTE
                due.append((timestamp, side, entry, spot, target, minutes, close_time))
        needed = {close - MINUTE for *_, close in due if close <= now}
        full_minutes = set()
        for timestamp, *_, close in due:
            if close <= now:
                start = (timestamp + MINUTE - 1) // MINUTE * MINUTE
                full_minutes.update(range(start, close, MINUTE))
        perps = candle_prices("linear", symbol, full_minutes)
        spots = candle_prices("spot", symbol, needed)
        for timestamp, side, entry, spot, target, minutes, close in due:
            direction = 1 if side == "Buy" else -1
            def movement(value, initial):
                if value is None:
                    return "missing"
                return f"{direction * (value / initial - 1) * 100:+.2f}%"
            start = datetime.fromtimestamp(timestamp / 1000, timezone.utc).strftime("%m-%d %H:%M:%S")
            key = close - MINUTE
            if close > now:
                print(start, symbol, side, minutes, "pending", sep=" | ")
                continue
            first_full = (timestamp + MINUTE - 1) // MINUTE * MINUTE
            last_full_end = (timestamp + minutes * MINUTE) // MINUTE * MINUTE
            bars = [perps.get(t) for t in range(first_full, last_full_end, MINUTE)]
            touched = any(b and (b[0] >= target if direction == 1 else b[1] <= target) for b in bars)
            coverage = "yes" if touched else "missing" if None in bars else "no"
            print(start, symbol, side, minutes, movement(spot, entry), movement(target, entry),
                  movement(perps[key][2] if key in perps else None, entry),
                  movement(spots[key][2] if key in spots else None, spot), coverage, sep=" | ")


if __name__ == "__main__":
    review()
