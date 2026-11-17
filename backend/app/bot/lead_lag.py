"""Paper experiment. From backend run python -m app.bot.lead_lag --seconds 120."""
import argparse
import asyncio
import csv
import gzip
import json
import time
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from pathlib import Path

from websockets.asyncio.client import connect

SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
FEE = 0.00055
SLIP = 0.0001
DELAY_MS = 250
NOTIONAL = 100.0


@dataclass
class Quote:
    venue: str
    symbol: str
    received: int
    exchange: int
    bid: float
    ask: float
    bid_size: float
    ask_size: float

    @property
    def mid(self):
        return (self.bid + self.ask) / 2


@dataclass
class Order:
    direction: int
    target: float
    signal_time: int
    entry: float = 0
    exit_due: int = 0
    reason: str = ""


class Experiment:
    def __init__(self):
        self.bybit = {}
        self.history = defaultdict(lambda: deque(maxlen=6))
        self.orders = {}
        self.counts = Counter()
        self.max_gap_bps = 0.0
        self.trades = []

    def update(self, q):
        self.counts[q.venue] += 1
        if not 0 <= q.received - q.exchange <= 1000 or not 0 < q.bid <= q.ask:
            self.counts["invalid_or_late"] += 1
            return
        if q.venue == "bybit":
            self.bybit[q.symbol] = q
            if q.symbol in self.orders:
                self.execute(q, self.orders[q.symbol])
            return
        book = self.bybit.get(q.symbol)
        if book is None or not 0 <= q.received - book.received <= 500:
            return
        history = self.history[q.symbol]
        if history and q.mid == history[-1][1]:
            return
        history.append((q.received, q.mid, book.mid))
        if len(history) < 6 or q.received - history[0][0] > 2000:
            return
        self.counts["six_price_windows"] += 1
        _, first, initial_bybit = history[0]
        direction = 1 if q.mid > first else -1
        target = initial_bybit * q.mid / first
        price = book.ask if direction == 1 else book.bid
        edge = direction * (target / price - 1)
        self.max_gap_bps = max(self.max_gap_bps, edge * 10000)
        if q.mid == first or edge <= 2 * (FEE + SLIP):
            return
        if q.symbol not in self.orders and len(self.orders) < 2:
            self.orders[q.symbol] = Order(direction, target, q.received)
            self.counts["signals"] += 1

    def execute(self, q, order):
        d = order.direction
        age = q.received - order.signal_time
        if not order.entry:
            if age < DELAY_MS:
                return
            price = q.ask if d == 1 else q.bid
            size = q.ask_size if d == 1 else q.bid_size
            if age > 1000 or size * price < NOTIONAL or d * (order.target / price - 1) <= 2 * (FEE + SLIP):
                self.counts["expired_entries"] += 1
                del self.orders[q.symbol]
                return
            order.entry = price * (1 + d * SLIP)
            self.counts["fills"] += 1
            return
        price = q.bid if d == 1 else q.ask
        if not order.exit_due:
            if d * (price - order.target) >= 0:
                order.reason = "target"
            elif d * (price / order.entry - 1) <= -0.0015:
                order.reason = "stop"
            elif age >= 5000:
                order.reason = "timeout"
            else:
                return
            order.exit_due = q.received + DELAY_MS
        size = q.bid_size if d == 1 else q.ask_size
        qty = NOTIONAL / order.entry
        if q.received >= order.exit_due and size >= qty:
            exit_price = price * (1 - d * SLIP)
            pnl = qty * (d * (exit_price - order.entry) - FEE * (exit_price + order.entry))
            self.trades.append(dict(symbol=q.symbol, side=d, signal_ms=order.signal_time,
                                    closed_ms=q.received, entry=order.entry, target=order.target,
                                    exit=exit_price, reason=order.reason, net_usdt=pnl))
            del self.orders[q.symbol]


async def capture(venue, writer, experiment):
    if venue == "binance":
        streams = "/".join(s.lower() + "@bookTicker" for s in SYMBOLS)
        url = "wss://fstream.binance.com/public/stream?streams=" + streams
    else:
        url = "wss://stream.bybit.com/v5/public/linear"
    async with connect(url, close_timeout=1) as socket:
        if venue == "bybit":
            await socket.send(json.dumps({"op": "subscribe", "args": ["orderbook.1." + s for s in SYMBOLS]}))
        async for raw in socket:
            received = time.time_ns() // 1_000_000
            msg = json.loads(raw)
            if msg.get("success") is False or "error" in msg:
                raise RuntimeError(str(msg))
            if "data" not in msg:
                continue
            row = msg["data"]
            if venue == "binance":
                ts = row["T"]
                bid, ask, bs, az = row["b"], row["a"], row["B"], row["A"]
            else:
                ts = msg["cts"]
                if not row["b"] or not row["a"]:
                    experiment.bybit.pop(row["s"], None)
                    continue
                (bid, bs), (ask, az) = row["b"][0], row["a"][0]
            quote = Quote(venue, row["s"], received, ts, float(bid), float(ask), float(bs), float(az))
            writer.writerow(vars(quote).values())
            experiment.update(quote)
        raise ConnectionError(f"{venue} feed closed during capture")


async def run(seconds, path):
    experiment = Experiment()
    with gzip.open(path, "xt") as output:
        writer = csv.writer(output)
        writer.writerow(Quote.__annotations__)
        tasks = [asyncio.create_task(capture(v, writer, experiment)) for v in ("binance", "bybit")]
        try:
            done, _ = await asyncio.wait(tasks, timeout=seconds, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    return experiment


def replay(path):
    experiment = Experiment()
    with gzip.open(path, "rt") as source:
        for row in csv.DictReader(source):
            experiment.update(Quote(row["venue"], row["symbol"], int(row["received"]), int(row["exchange"]),
                                    float(row["bid"]), float(row["ask"]),
                                    float(row["bid_size"]), float(row["ask_size"])))
    return experiment


def report(experiment, path):
    if not all(experiment.counts[v] for v in ("binance", "bybit")):
        raise RuntimeError("Incomplete capture: a feed supplied no quotes")
    print(json.dumps(dict(counts=experiment.counts, max_gap_bps=round(experiment.max_gap_bps, 3),
                          closed=experiment.trades, outstanding={k: vars(v) for k, v in experiment.orders.items()},
                          quotes=str(path)), indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=120)
    parser.add_argument("--output", type=Path, default=Path(f"lead-lag-{int(time.time())}.csv.gz"))
    parser.add_argument("--replay", type=Path, help="Re-run a recorded capture in original arrival order")
    args = parser.parse_args()
    if args.seconds <= 0:
        parser.error("--seconds must be positive")
    result = replay(args.replay) if args.replay else asyncio.run(run(args.seconds, args.output))
    report(result, args.replay or args.output)
