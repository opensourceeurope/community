#!/usr/bin/env python3
"""Reads the Wise help pages the payout list cites with a real browser, and writes their text as JSON.

    xvfb-run -a python3 automation/scripts/read-wise-pages.py OUT.json

Wise answers a plain request from a GitHub runner with 403, but serves a full
Chromium on a virtual screen, driven by Playwright. The output maps each URL to
the page's text, or to {"error": "..."}. check-payout-sources.py reads it
through WISE_PAGES and falls back to a plain request for any page missing.
"""
from __future__ import annotations

import json
import pathlib
import re
import sys

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[2]
USER_AGENT = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/140.0.0.0 Safari/537.36")


def wise_urls() -> list[str]:
    text = (ROOT / "automation/data/payout-countries.yaml").read_text(encoding="utf-8")
    return sorted(set(re.findall(r"https://wise\.com/[^\s'\"}]+", text)))


def main() -> int:
    out: dict = {}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=False, args=["--disable-blink-features=AutomationControlled"])
        page = browser.new_context(user_agent=USER_AGENT, locale="en-US").new_page()
        for url in wise_urls():
            try:
                response = page.goto(url, wait_until="domcontentloaded", timeout=60000)
                if response is not None and response.status >= 400:
                    out[url] = {"error": f"HTTP {response.status}"}
                    continue
                out[url] = " ".join(page.inner_text("body").split())
            except Exception as exc:  # noqa: BLE001 - one page failing must not lose the others
                out[url] = {"error": f"{type(exc).__name__}: {exc}"[:200]}
        browser.close()
    pathlib.Path(sys.argv[1]).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print({url: (text if isinstance(text, dict) else f"{len(text)} chars") for url, text in out.items()})
    return 0


if __name__ == "__main__":
    sys.exit(main())
