"""Capture the Grafana dashboard for the README (make grafana-shot; ADR 0013).

Opens a visible Chromium window at Grafana's sign-in page and waits for *you* to sign in: the
script never reads or types the Grafana password. Once the TenderWatch dashboard has loaded, it
saves a full-page screenshot to docs/media/grafana-dashboard.png. The dashboard holds aggregate
counts and route templates only; the page text is checked against IDENTIFIER_PATTERN first, and
one hit aborts. Needs the ops profile running and the `media` dependency group.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

from tenderwatch.privacy import IDENTIFIER_PATTERN

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "media" / "grafana-dashboard.png"
VIEW = {"width": 1600, "height": 1000}
WAIT_MS = 5 * 60 * 1000


def main() -> int:
    base = f"http://127.0.0.1:{os.environ.get('GRAFANA_PORT', '3000')}"
    dash = f"{base}/d/tenderwatch?orgId=1&from=now-3h&to=now&kiosk"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=False, args=["--start-maximized", "--window-position=0,0"]
        )
        page = browser.new_page(viewport=VIEW, device_scale_factor=1)
        page.goto(dash)
        if "/login" in page.url:
            print("Sign in to Grafana in the window that opened (5 minutes)...", flush=True)
            # Grafana's sign-in moves on with client-side routing, not a page load: poll.
            page.wait_for_function(
                "() => !location.pathname.startsWith('/login')", timeout=WAIT_MS, polling=500
            )
            page.goto(dash)
        page.wait_for_selector("text=Seconds per step", timeout=60_000)
        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(3000)  # let the panels finish drawing
        text = page.inner_text("body")
        if IDENTIFIER_PATTERN.search(text):
            print("identifier found on the dashboard; no screenshot written", file=sys.stderr)
            browser.close()
            return 1
        OUT.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(OUT), full_page=True)
        browser.close()
    print(f"wrote {OUT.relative_to(ROOT).as_posix()}: {OUT.stat().st_size / 2**10:,.0f} KiB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
