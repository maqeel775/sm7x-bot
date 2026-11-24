"""Report fixed seven-day Demo cohorts from actual fills without changing orders."""
import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.database import SessionLocal
from app.models import BotTrade

START = datetime(2026, 11, 25, tzinfo=timezone.utc)
END = START + timedelta(days=7)


def compare(rows, start, end, now):
    # Each variant can enter only trades actually filled by the baseline.
    rows = sorted(rows, key=lambda row: row.signal["paper_entry"]["decision_ms"])
    report = {}
    for variant in ("control", "cooldown", "profit_floor", "both"):
        accepted = []
        blocked = defaultdict(list)
        for row in rows:
            plan = row.signal["paper_entry"]
            decision = datetime.fromtimestamp(plan["decision_ms"] / 1000, timezone.utc)
            if not start <= decision < min(end, now):
                continue
            key = (row.user_id, row.symbol)
            if variant in ("cooldown", "both") and any(
                closed <= decision < closed + timedelta(minutes=30) for closed in blocked[key]
            ):
                continue
            if variant in ("profit_floor", "both") and (
                not plan["trail_enabled"] or plan["planned_loss"] <= 0
                or plan["planned_lock"] < .03 * plan["planned_loss"]
            ):
                continue
            accepted.append(row)
            if row.exit_reason == "stop_loss" and row.closed_at:
                blocked[key].append(row.closed_at)
        days = {}
        for row in accepted:
            if row.closed_at and start <= row.closed_at < min(now, end) and row.pnl is not None:
                day = row.closed_at.date().isoformat()
                days[day] = days.get(day, 0) + row.pnl
        completed = {}
        day = start
        while day + timedelta(days=1) <= min(now, end):
            date = day.date().isoformat()
            completed[date] = days.get(date, 0)
            day += timedelta(days=1)
        report[variant] = dict(fills=len(accepted), net=round(sum(days.values()), 4),
            pending_settlements=sum(bool(r.closed_at and r.closed_at < end and r.pnl is None) for r in accepted),
            outstanding_at_cutoff=sum(r.closed_at is None or r.closed_at >= min(end, now) for r in accepted),
            daily={d: round(p, 4) for d, p in {**completed, **days}.items()},
            profitable_complete_days=sum(p > 0 for p in completed.values()),
            worst_complete_day=round(min(completed.values()), 4) if completed else None)
    return report


def main():
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        rows = db.scalars(select(BotTrade).where(BotTrade.network == "demo trading",
            BotTrade.status.in_(("open", "closing", "closed")), BotTrade.opened_at >= START, BotTrade.opened_at < min(END, now),
            BotTrade.signal["paper_entry"].as_string().is_not(None))).all()
        print(json.dumps({v: compare([r for r in rows if r.exchange_name == v], START, END, now)
                          for v in ("Bybit", "BingX", "WEEX")}, indent=2))


if __name__ == "__main__":
    main()
