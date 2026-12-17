"""SevenRooms availability via its public booking-widget API (many restaurants' "own" portals)."""
from __future__ import annotations

import datetime as dt
import re

import requests

from ..common import UA, Slot, time_window

API = "https://www.sevenrooms.com/api-yoa/availability/widget/range"
CHUNK_DAYS = 3


def _slug(spec: dict) -> str:
    if spec.get("venue"):
        return spec["venue"]
    m = re.search(r"sevenrooms\.com/(?:reservations|explore)/([^/?#]+)", spec.get("url", ""))
    if not m:
        raise RuntimeError("SevenRooms entry needs `venue` or a sevenrooms.com/reservations/<venue> `url`")
    return m.group(1)


def fetch(spec: dict, days: list[dt.date], party: int) -> list[Slot]:
    slug = _slug(spec)
    lo, hi = time_window(spec)
    mid = ((lo + hi) // 2) // 15 * 15
    slots: list[Slot] = []
    remaining = list(days)
    while remaining:
        start = remaining[0]
        span = {start + dt.timedelta(days=i) for i in range(CHUNK_DAYS)}
        remaining = [d for d in remaining if d not in span]
        r = requests.get(API, params={
            "venue": slug,
            "time_slot": f"{mid // 60:02d}:{mid % 60:02d}",
            "party_size": party,
            "halo_size_interval": 16,  # +/- 4 hours around time_slot
            "start_date": start.strftime("%m-%d-%Y"),
            "num_days": CHUNK_DAYS,
            "channel": "SEVENROOMS_WIDGET",
        }, headers={"User-Agent": UA}, timeout=25)
        r.raise_for_status()
        availability = ((r.json().get("data") or {}).get("availability")) or {}
        for shifts in availability.values():
            for shift in shifts or []:
                for t in shift.get("times", []):
                    iso = t.get("time_iso")
                    if not iso or t.get("type", "book") != "book":
                        continue  # "request" = waitlist/request-only, not bookable
                    when = dt.datetime.strptime(iso[:16], "%Y-%m-%d %H:%M")
                    label = shift.get("shift_category", "") or ""
                    url = (f"https://www.sevenrooms.com/reservations/{slug}"
                           f"?date={when.date()}&party_size={party}")
                    slots.append(Slot(when.date(), when.hour * 60 + when.minute, label.title(), url))
    return slots
