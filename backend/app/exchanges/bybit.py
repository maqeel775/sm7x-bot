"""Bybit V5 API client.

Signing, from Bybit's integration guide: HMAC-SHA256, keyed with the API secret,
over  timestamp + api_key + recv_window + (query string or JSON body),  sent as
hex in X-BAPI-SIGN.
"""

import hashlib
import hmac
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from app.config import settings
from app.exchanges.base import ExchangeError, KeyInfo

NAME = "Bybit"
RECV_WINDOW = "5000"  # milliseconds a signed request stays valid
TIMEOUT_SECONDS = 10

# Bybit retCode values that mean something specific about the key.
_KEY_ERRORS = {
    10003: "Bybit does not recognise this API key. Check that it is copied in full.",
    10004: "The API secret does not match this API key. Copy the secret again.",
    10005: "Bybit says this key has no permission. Turn on Read-Write with trading on the key.",
    10010: "This key is locked to other IP addresses. Add this server's IP to the key on Bybit, or create a key without an IP restriction.",
    33004: "This API key has expired. Create a new one on Bybit.",
}
_CLOCK_ERROR = 10002


def _site() -> str:
    """Which Bybit site BYBIT_BASE_URL points at, in words."""
    url = settings.bybit_base_url
    if "testnet" in url:
        return "testnet"
    if "demo" in url:
        return "demo trading"
    return "main site"


def _unknown_key() -> ExchangeError:
    # Keys from one Bybit site are unknown to the others, so say which one was asked.
    return ExchangeError(
        f"Bybit ({_site()}) does not recognise this API key. Check that it is copied in full "
        f"and was created on the Bybit {_site()}."
    )


def sign(api_secret: str, timestamp: str, api_key: str, payload: str) -> str:
    message = timestamp + api_key + RECV_WINDOW + payload
    return hmac.new(api_secret.encode(), message.encode(), hashlib.sha256).hexdigest()


def _get(path: str, api_key: str, api_secret: str, params: dict | None = None) -> dict:
    """A signed GET. Returns the "result" part of Bybit's answer or raises ExchangeError."""
    query = urllib.parse.urlencode(params or {})
    timestamp = str(int(time.time() * 1000))
    url = settings.bybit_base_url.rstrip("/") + path + (f"?{query}" if query else "")
    request = urllib.request.Request(
        url,
        method="GET",
        headers={
            "X-BAPI-API-KEY": api_key,
            "X-BAPI-TIMESTAMP": timestamp,
            "X-BAPI-RECV-WINDOW": RECV_WINDOW,
            "X-BAPI-SIGN": sign(api_secret, timestamp, api_key, query),
            "Accept": "application/json",
            "User-Agent": "SM7X/0.1",
        },
    )

    http_status = 200
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            raw = response.read()
    except urllib.error.HTTPError as error:
        http_status = error.code
        raw = error.read()
    except (urllib.error.URLError, TimeoutError, OSError):
        raise ExchangeError("Could not reach Bybit. Check the internet connection and try again.", 502) from None

    try:
        data = json.loads(raw)
        code = int(data["retCode"])
    except (ValueError, KeyError, TypeError):
        # No readable answer. Bybit does this for unknown keys (401) and blocked regions (403).
        if http_status == 401:
            raise _unknown_key() from None
        if http_status == 403:
            raise ExchangeError(
                "Bybit refused the connection (403). It blocks some countries and rate-limits busy IP addresses.", 502
            ) from None
        raise ExchangeError(f"Bybit gave an unexpected answer (HTTP {http_status}). Try again shortly.", 502) from None

    if code == 0:
        result = data.get("result")
        return result if isinstance(result, dict) else {}
    if code == 10003:
        raise _unknown_key()
    if code in _KEY_ERRORS:
        raise ExchangeError(_KEY_ERRORS[code])
    if code == _CLOCK_ERROR:
        raise ExchangeError("Bybit rejected the request time. Set this server's clock to update automatically.", 502)
    message = str(data.get("retMsg") or "unknown error")[:200]
    raise ExchangeError(f"Bybit rejected the key: {message} (code {code}).")


def _parse_time(value) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    # Bybit sends a year-1970 or far-future date for keys that do not expire.
    if parsed.year < 2000 or parsed.year > 2100:
        return None
    return parsed


def check_key(api_key: str, api_secret: str) -> KeyInfo:
    """Ask Bybit about the key (GET /v5/user/query-api). Proves key and secret are valid."""
    info = _get("/v5/user/query-api", api_key, api_secret)

    permissions = info.get("permissions")
    if not isinstance(permissions, dict):
        permissions = {}

    def granted(group: str) -> list:
        value = permissions.get(group)
        return value if isinstance(value, list) else []

    wallet = granted("Wallet")
    read_only = info.get("readOnly") not in (0, "0")
    trading = granted("ContractTrade") or granted("Spot") or granted("Derivatives")

    return KeyInfo(
        can_trade=bool(trading) and not read_only,
        can_withdraw="Withdraw" in wallet,
        can_transfer="AccountTransfer" in wallet or "SubMemberTransfer" in wallet,
        expires_at=_parse_time(info.get("expiredAt")),
    )
