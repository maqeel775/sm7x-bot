"""Compare a fresh dashboard snapshot with the saved state and post changes.

A snapshot is JSON shaped like futures_state.json:
    {"open":    [[symbol, direction, entry, tp, sl, openedAt], ...],
     "pending": [[symbol, direction, entry, tp, sl, openedAt], ...],
     "closed":  [[symbol, direction, entry, exit, outcome, closedAt], ...]}

Usage:
    python3 signal_bot.py --snapshot snap.json --dry-run   # print, send nothing
    python3 signal_bot.py --snapshot snap.json             # send + save state
    python3 signal_bot.py --fetch --dry-run                # read the dashboard live
"""

import argparse
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).parent
STATE = HERE / "futures_state.json"
SENDER = HERE / "telegram_alert.py"

FNV_OFFSET = 14695981039346656037
FNV_PRIME = 1099511628211
STRIP = str.maketrans("", "", "▲▼$ ,")


def norm(value):
    return str(value).translate(STRIP).lower()


def fnv_key(fields):
    """FNV-1a 64-bit over the normalised fields joined with '|'."""
    h = FNV_OFFSET
    for byte in "|".join(norm(f) for f in fields).encode():
        h = ((h ^ byte) * FNV_PRIME) & 0xFFFFFFFFFFFFFFFF
    return f"{h:016x}"


def trade_id(row):
    """Identity of an open/pending trade: symbol, direction, entry, openedAt."""
    return fnv_key([row[0], row[1], row[2], row[5]])


def arrow(direction):
    return "🟢 LONG" if norm(direction) == "long" else "🔴 SHORT"


def msg_new(row, pending=False):
    sym, d, entry, tp, sl, opened = row[:6]
    lev = f" · {row[6]}" if len(row) > 6 and row[6] else ""
    head = "⏳ PENDING" if pending else "🚨 NEW SIGNAL"
    return (f"{head}\n{arrow(d)} {sym}{lev}\n\nEntry: {entry}\nTake profit: {tp}\n"
            f"Stop loss: {sl}\n\n🕒 {opened}")


def msg_update(old, new):
    sym, d = new[0], new[1]
    lines = [f"✏️ UPDATE {arrow(d)} {sym}"]
    if norm(old[3]) != norm(new[3]):
        lines.append(f"Take profit: {old[3]} → {new[3]}")
    if norm(old[4]) != norm(new[4]):
        lines.append(f"Stop loss: {old[4]} → {new[4]}")
    return "\n".join(lines)


def msg_activated(row):
    return f"✅ ACTIVATED {arrow(row[1])} {row[0]}\nEntry: {row[2]}"


def msg_closed(row):
    sym, d, entry, exit_, outcome, closed = row[:6]
    pnl, roi = (row[6], row[7]) if len(row) >= 8 else ("", "")
    win = (pnl or outcome).strip().startswith("+") or "tp" in norm(outcome)
    result = f"{roi} ({pnl})" if roi else outcome
    return (f"{'🏆' if win else '🛑'} CLOSED {arrow(d)} {sym}\n\nEntry: {entry}\n"
            f"Exit: {exit_}\nResult: {result}\n\n🕒 {closed}")


def diff(state, snap):
    """Return a list of (event_key, message) in posting order."""
    events = []
    old_open = {trade_id(r): r for r in state.get("open", [])}
    old_pending = {trade_id(r): r for r in state.get("pending", [])}
    seen_closed = set(state.get("historicalClosed", []))

    # Closures first, so a slot that closed and reopened reads naturally.
    for row in snap.get("closed", []):
        key = fnv_key(row[:6])
        if key not in seen_closed:
            events.append(("closed:" + key, msg_closed(row)))

    for row in snap.get("pending", []):
        tid = trade_id(row)
        if tid not in old_pending:
            events.append(("pending:" + tid, msg_new(row, pending=True)))
        elif [norm(x) for x in old_pending[tid][3:5]] != [norm(x) for x in row[3:5]]:
            events.append((f"update:{tid}:{fnv_key(row[3:5])}",
                           msg_update(old_pending[tid], row)))

    for row in snap.get("open", []):
        tid = trade_id(row)
        if tid in old_open:
            if [norm(x) for x in old_open[tid][3:5]] != [norm(x) for x in row[3:5]]:
                events.append((f"update:{tid}:{fnv_key(row[3:5])}",
                               msg_update(old_open[tid], row)))
        elif tid in old_pending:
            events.append(("activated:" + tid, msg_activated(row)))
        else:
            events.append(("open:" + tid, msg_new(row)))
    return events


def send(event, message, to=None):
    target = ["--to", to] if to else []
    result = subprocess.run([sys.executable, str(SENDER), "--event", event, *target],
                            input=message, text=True, capture_output=True)
    out = (result.stdout + result.stderr).strip()
    print(f"[{event}] {out}")
    return result.returncode == 0


def save_state(state, snap):
    closed = list(state.get("historicalClosed", []))
    known = set(closed)
    for row in snap.get("closed", []):
        key = fnv_key(row[:6])
        if key not in known:
            closed.append(key)
            known.add(key)
    state.update(historicalClosed=closed, open=snap.get("open", []),
                 pending=snap.get("pending", []))
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False))
    tmp.replace(STATE)


def main():
    p = argparse.ArgumentParser()
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--snapshot", help="JSON file with open/pending/closed")
    src.add_argument("--fetch", action="store_true", help="read the dashboard live")
    p.add_argument("--dry-run", action="store_true", help="print, don't send or save")
    p.add_argument("--to", help="send to this chat instead of the channel")
    p.add_argument("--max-closed", type=int, default=5,
                   help="refuse to post more closures than this in one run")
    args = p.parse_args()

    if args.fetch:
        from dashboard_reader import fetch_snapshot
        snap = fetch_snapshot()
    else:
        snap = json.loads(Path(args.snapshot).read_text())

    if not snap.get("open") and not snap.get("closed"):
        sys.exit("Snapshot is empty. Refusing to treat that as 'everything closed'.")

    state = json.loads(STATE.read_text())
    events = diff(state, snap)
    new_closed = sum(e.startswith("closed:") for e, _ in events)
    if new_closed > args.max_closed and not args.dry_run:
        sys.exit(f"{new_closed} 'new' closed trades at once looks like a key mismatch, "
                 f"not real closures. Check with --dry-run, or raise --max-closed.")
    if not events:
        print("No changes.")
    for event, message in events:
        if args.dry_run:
            print(f"--- {event}\n{message}\n")
        elif not send(event, message, args.to):
            sys.exit("Stopped: a message did not go through. State not saved.")
    if not args.dry_run:
        save_state(state, snap)


if __name__ == "__main__":
    main()
