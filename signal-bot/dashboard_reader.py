"""Read the Futures trade tables from the waqarzaka.net dashboard.

Two ways to stay signed in:
  * Mac (has a screen): a Chrome profile in ./chrome-profile.
        python dashboard_reader.py --login           # sign in yourself, close window
        python dashboard_reader.py --export-session  # writes session.json
  * Server (no screen): ./session.json, copied from the Mac. Each successful
    read saves the refreshed session back to that file.

    python dashboard_reader.py                        # prints the snapshot JSON
"""

import argparse
import json
import os
from pathlib import Path
import re
import sys

from playwright.sync_api import sync_playwright

URL = "https://waqarzaka.net/dashboard"
HERE = Path(__file__).parent
PROFILE = HERE / "chrome-profile"
SESSION = HERE / "session.json"
# The dashboard prints times in the browser's time zone, and trade keys include
# those times, so every machine must read in the same zone.
TIMEZONE = os.environ.get("SIGNAL_TZ", "Asia/Karachi")
CONTEXT = dict(timezone_id=TIMEZONE, locale="en-US", viewport={"width": 1280, "height": 1600})

# Reads every table on the page as {heading-row: [cells...]}.
TABLES_JS = """() => [...document.querySelectorAll('table')].map(t => ({
  head: [...t.querySelectorAll('thead th')].map(th => th.innerText.trim().toUpperCase()),
  rows: [...t.querySelectorAll('tbody tr')].map(tr =>
          [...tr.children].map(td => [...td.childNodes].map(n => n.textContent).join(' ')
                                  .replace(/\\s+/g, ' ').replace(/\\$ /g, '$').trim()))
}))"""

READY_JS = """() => [...document.querySelectorAll('button')].some(b => /^futures$/i.test(b.innerText.trim()))
                 || location.pathname !== '/dashboard'
                 || document.querySelector('input[type=password]')"""


class NotSignedIn(Exception):
    pass


def leverage(balance_cell):
    match = re.search(r"\s(\d+x)$", balance_cell or "")
    return match.group(1) if match else ""


def parse(tables):
    snap = {"open": [], "pending": [], "closed": []}
    for table in tables:
        head = table["head"]
        col = {name: i for i, name in enumerate(head)}
        get = lambda row, name: row[col[name]] if name in col and col[name] < len(row) else ""
        if "OPENED" in col and "TP" in col:
            kind = "pending" if "PENDING" in " ".join(head) else "open"
            for r in table["rows"]:
                snap[kind].append([get(r, "COIN"), get(r, "POSITION"), get(r, "ENTRY"),
                                   get(r, "TP"), get(r, "SL"), get(r, "OPENED"),
                                   leverage(get(r, "BALANCE USED"))])
        elif "CLOSED" in col and "EXIT" in col:
            for r in table["rows"]:
                snap["closed"].append([get(r, "COIN"), get(r, "POSITION"), get(r, "ENTRY"),
                                       get(r, "EXIT"), get(r, "OUTCOME"), get(r, "CLOSED"),
                                       get(r, "PNL"), get(r, "ROI")])
    return snap


def read_page(page):
    page.goto(URL, wait_until="domcontentloaded", timeout=60000)
    # Signed out, /dashboard redirects to the homepage or the login form.
    page.wait_for_function(READY_JS, timeout=45000)
    if (not page.url.rstrip("/").endswith("/dashboard")
            or page.locator("input[type=password]").count()):
        raise NotSignedIn("Not signed in to waqarzaka.net. Sign in on the Mac and "
                          "copy a fresh session.json (see README).")
    page.get_by_role("button", name=re.compile("^futures$", re.I)).click()
    page.wait_for_selector("table tbody tr", timeout=30000)
    page.wait_for_timeout(1500)
    return parse(page.evaluate(TABLES_JS))


def fetch_snapshot(headless=True):
    with sync_playwright() as p:
        if PROFILE.is_dir():
            context = p.chromium.launch_persistent_context(
                str(PROFILE), channel="chrome", headless=headless, **CONTEXT)
            browser = None
        elif SESSION.is_file():
            browser = p.chromium.launch(headless=headless)
            context = browser.new_context(storage_state=str(SESSION), **CONTEXT)
        else:
            raise NotSignedIn("No chrome-profile/ or session.json here. See README.")
        try:
            snap = read_page(context.new_page())
            if browser:  # keep the server's session file fresh
                tmp = SESSION.with_suffix(".tmp")
                context.storage_state(path=str(tmp))
                os.chmod(tmp, 0o600)
                tmp.replace(SESSION)
        finally:
            context.close()
            if browser:
                browser.close()
    if not snap["open"] and not snap["closed"]:
        raise RuntimeError("Dashboard loaded but no trade tables were found.")
    return snap


def login():
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            str(PROFILE), channel="chrome", headless=False, **CONTEXT)
        page = context.new_page()
        page.goto("https://waqarzaka.net/login")
        print("Sign in in the Chrome window, open the dashboard, then close the window.")
        page.wait_for_event("close", timeout=0)
        context.close()


def export_session():
    """Save the Mac profile's sign-in (cookies + local storage) to session.json."""
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            str(PROFILE), channel="chrome", headless=True, **CONTEXT)
        try:
            read_page(context.new_page())  # proves the sign-in works
            context.storage_state(path=str(SESSION))
            os.chmod(SESSION, 0o600)
        finally:
            context.close()
    print(f"Wrote {SESSION}. Copy it to the server; keep it private.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--login", action="store_true")
    ap.add_argument("--export-session", action="store_true")
    ap.add_argument("--show", action="store_true", help="run with a visible window")
    a = ap.parse_args()
    try:
        if a.login:
            login()
        elif a.export_session:
            export_session()
        else:
            print(json.dumps(fetch_snapshot(headless=not a.show), indent=2, ensure_ascii=False))
    except NotSignedIn as e:
        sys.exit(str(e))
