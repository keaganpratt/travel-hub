"""OpenTable availability (EXPERIMENTAL).

OpenTable blocks plain HTTP clients, so this loads the restaurant page in a headless
browser and reads the availability data the page itself requests. Expect it to break
when OpenTable changes their site; OpenTable's own "Notify me" in their app is a good backup.
"""
from __future__ import annotations

import datetime as dt

from ..common import UA, Slot, time_window

MAX_DAYS = 10  # each day is a full page load; keep runs short


def _walk(obj):
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from _walk(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v)


def fetch(spec: dict, days: list[dt.date], party: int) -> list[Slot]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        raise RuntimeError("playwright not installed (the workflow installs it when an "
                           "opentable restaurant is configured)") from e
    base = spec["url"].split("?")[0]
    lo, hi = time_window(spec)
    mid = ((lo + hi) // 2) // 30 * 30
    hhmm = f"{mid // 60:02d}:{mid % 60:02d}"
    slots: set[Slot] = set()
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(user_agent=UA)
        for day in days[:MAX_DAYS]:
            captured: list = []

            def on_response(resp):
                if "/dapi/" in resp.url:
                    try:
                        captured.append(resp.json())
                    except Exception:
                        pass

            page.on("response", on_response)
            url = f"{base}?covers={party}&dateTime={day}T{hhmm}"
            try:
                page.goto(url, wait_until="networkidle", timeout=45000)
            finally:
                page.remove_listener("response", on_response)
            for blob in captured:
                for node in _walk(blob):
                    if node.get("isAvailable") and isinstance(node.get("timeOffsetMinutes"), int):
                        m = mid + node["timeOffsetMinutes"]
                        slots.add(Slot(day, m, "", url))
        browser.close()
    return sorted(slots, key=lambda s: (s.date, s.minutes))
