"""Send verified dashboard events to the configured Telegram group."""

import argparse
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen


GROUP = "@sm7xtradingfamily"
# Where alerts go unless --to is given. Set TELEGRAM_CHAT to a private chat id
# to send there instead of the channel.
DEFAULT_CHAT = os.environ.get("TELEGRAM_CHAT") or GROUP
SERVICE = "sm7x-futures-telegram"
STATE = Path(__file__).with_name("telegram_delivery.sqlite")


class Rejected(Exception):
    """Telegram explicitly rejected the request."""


def get_token():
    """TELEGRAM_BOT_TOKEN from the environment (server), else the Mac Keychain."""
    if os.environ.get("TELEGRAM_BOT_TOKEN"):
        return os.environ["TELEGRAM_BOT_TOKEN"].strip()
    if sys.platform != "darwin":
        raise SystemExit("TELEGRAM_BOT_TOKEN is not set.")
    return token_from_keychain()


def token_from_keychain():
    result = subprocess.run(
        ["/usr/bin/security", "find-generic-password", "-s", SERVICE,
         "-a", GROUP[1:], "-w"],
        capture_output=True, text=True,
    )
    if result.returncode or not result.stdout.strip():
        raise SystemExit("Telegram token unavailable in the local Keychain.")
    return result.stdout.strip()


def api(token, method, **data):
    url = "https://api.telegram.org/bot" + token + "/" + method
    request = Request(url, data=json.dumps(data).encode(),
                      headers={"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=20) as response:
            body = json.load(response)
    except HTTPError as error:
        if 400 <= error.code < 500:
            raise Rejected(f"Telegram rejected {method} (HTTP {error.code}).") from None
        raise RuntimeError("Telegram response uncertain.") from None
    except (OSError, ValueError):
        raise RuntimeError("Telegram connection or response unavailable.") from None
    if not body.get("ok"):
        raise Rejected(f"Telegram rejected {method}.")
    return body["result"]


def destination(token, target=GROUP):
    bot = api(token, "getMe")
    chat = api(token, "getChat", chat_id=target)
    if chat.get("type") == "private":
        return chat["id"], bot["username"]
    if chat.get("type") not in {"group", "supergroup", "channel"}:
        raise SystemExit("The destination is not a Telegram group or channel.")
    member = api(token, "getChatMember", chat_id=chat["id"], user_id=bot["id"])
    role = member.get("status")
    if role in {"left", "kicked"}:
        raise SystemExit("Add the bot to the Telegram group.")
    if chat["type"] == "channel" and not member.get("can_post_messages"):
        raise SystemExit("Grant the bot Post Messages in the Telegram channel.")
    if chat["type"] != "channel" and role != "administrator":
        permissions = member if role == "restricted" else chat.get("permissions", {})
        if permissions.get("can_send_messages") is False:
            raise SystemExit("Grant the bot permission to send messages in the group.")
    return chat["id"], bot["username"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--event", help="Stable key for a new trade or update")
    parser.add_argument("--to", default=DEFAULT_CHAT,
                        help="channel @name or a private chat id (default: %(default)s)")
    args = parser.parse_args()
    if not args.check and not args.event:
        parser.error("Use --check or --event.")
    token = get_token()
    chat_id, name = destination(token, args.to)
    if args.check:
        print(f"@{name} can address {args.to} ({chat_id}). No message sent.")
        return
    message = sys.stdin.read().strip()
    if not message or len(message.encode("utf-16-le")) // 2 > 4096:
        raise SystemExit("Missing or oversized alert.")
    with sqlite3.connect(STATE) as db:
        db.execute("CREATE TABLE IF NOT EXISTS deliveries "
                   "(chat INTEGER, event TEXT, message_id INTEGER, PRIMARY KEY(chat,event))")
        with db:
            reserved = db.execute("INSERT OR IGNORE INTO deliveries VALUES (?,?,NULL)",
                                  (chat_id, args.event))
        if not reserved.rowcount:
            row = db.execute("SELECT message_id FROM deliveries WHERE chat=? AND event=?",
                             (chat_id, args.event)).fetchone()
            if row[0] is None:
                raise SystemExit("Prior delivery uncertain. Check the group before retrying.")
            print(f"Already delivered as message {row[0]}.")
            return
        try:
            result = api(token, "sendMessage", chat_id=chat_id, text=message)
        except Rejected:
            with db:
                db.execute("DELETE FROM deliveries WHERE chat=? AND event=?", (chat_id, args.event))
            raise
        with db:
            db.execute("UPDATE deliveries SET message_id=? WHERE chat=? AND event=?",
                       (result["message_id"], chat_id, args.event))
        print(f"Delivered message {result['message_id']}.")


if __name__ == "__main__":
    try:
        main()
    except (Rejected, RuntimeError) as error:
        sys.exit(str(error))
