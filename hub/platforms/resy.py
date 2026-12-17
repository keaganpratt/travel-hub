"""Resy availability (read-only). Uses your own Resy login: see README, 'Resy credentials'.

Polite by design, because it runs every couple of minutes on your account:
one calendar request per cycle, and a day's time slots are re-fetched only when that day's
status changes (newly released, a cancellation, sold out) or every FIND_REFRESH_SEC otherwise.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import time

import requests

from ..common import UA, Slot, log

API = "https://api.resy.com"
HORIZON_SCAN_DAYS = 60    # look past your dates too, to see how far out the restaurant books
FIND_REFRESH_SEC = 15 * 60

_venue_ids: dict[str, int] = {}
_last_status: dict[tuple, dict[dt.date, str]] = {}               # (vid, party) -> {day: status}
_find_cache: dict[tuple, tuple[float, list[Slot]]] = {}          # (vid, party, day) -> (when, slots)


def _headers() -> dict:
    key = os.getenv("RESY_API_KEY")
    if not key:
        raise RuntimeError("RESY_API_KEY secret is not set (see README: Resy credentials)")
    h = {
        "Authorization": f'ResyAPI api_key="{key}"',
        "Origin": "https://resy.com",
        "Referer": "https://resy.com/",
        "User-Agent": UA,
        "Accept": "application/json",
    }
    token = os.getenv("RESY_AUTH_TOKEN")
    if token:
        h["X-Resy-Auth-Token"] = token
        h["X-Resy-Universal-Auth"] = token
    return h


def _get(path: str, params: dict) -> dict:
    r = requests.get(API + path, params=params, headers=_headers(), timeout=25)
    if r.status_code in (401, 419):
        raise RuntimeError("Resy rejected the credentials: refresh RESY_AUTH_TOKEN / RESY_API_KEY")
    if r.status_code == 429:
        raise RuntimeError("Resy is rate-limiting: consider a longer check_every_minutes")
    r.raise_for_status()
    return r.json()


def _parse_url(url: str) -> tuple[str, str] | None:
    m = re.search(r"resy\.com/cities/([^/]+)/venues/([^/?#]+)", url or "")
    return (m.group(1), m.group(2)) if m else None


def venue_id(spec: dict) -> int:
    if spec.get("venue_id"):
        return int(spec["venue_id"])
    url = spec.get("url", "")
    if url in _venue_ids:
        return _venue_ids[url]
    parsed = _parse_url(url)
    if not parsed:
        raise RuntimeError("Resy entry needs `venue_id` or a resy.com/cities/<city>/venues/<slug> `url`")
    city, slug = parsed
    data = _get("/3/venue", {"url_slug": slug, "location": city})
    _venue_ids[url] = int(data["id"]["resy"])
    return _venue_ids[url]


def _book_url(spec: dict, vid: int, day: dt.date, party: int) -> str:
    base = (spec.get("url") or f"https://resy.com/?venue_id={vid}").split("?")[0]
    return f"{base}?date={day}&seats={party}"


def _calendar(vid: int, days: list[dt.date], party: int, info: dict) -> dict[dt.date, str] | None:
    """Day -> reservation status from Resy's calendar. None = calendar unavailable.
    Also records info["horizon"]: the furthest day that is bookable or sold out (i.e. released)."""
    statuses: dict[dt.date, str] = {}
    horizon: dt.date | None = None
    start = min(days[0], dt.date.today())
    last = max(days[-1], dt.date.today() + dt.timedelta(days=HORIZON_SCAN_DAYS))
    try:
        while start <= last:
            end = min(start + dt.timedelta(days=89), last)
            data = _get("/4/venue/calendar", {
                "venue_id": vid, "num_seats": party,
                "start_date": start.isoformat(), "end_date": end.isoformat(),
            })
            for item in data.get("scheduled", []):
                status = (item.get("inventory") or {}).get("reservation") or ""
                d = dt.date.fromisoformat(item["date"])
                statuses[d] = status
                if status in ("available", "sold-out"):
                    horizon = max(horizon or dt.date.min, d)
            start = end + dt.timedelta(days=1)
    except RuntimeError:
        raise
    except Exception as e:  # calendar shape changed or endpoint unavailable
        log(f"  resy calendar unavailable ({type(e).__name__}); checking days one by one", safe=True)
        return None
    if horizon:
        info["horizon"] = horizon.isoformat()
    return statuses


def _find(spec: dict, vid: int, day: dt.date, party: int) -> list[Slot]:
    data = _get("/4/find", {"lat": 0, "long": 0, "day": day.isoformat(),
                            "party_size": party, "venue_id": vid})
    slots = []
    for v in (data.get("results") or {}).get("venues") or []:
        for s in v.get("slots", []):
            start = (s.get("date") or {}).get("start")  # "2027-01-15 19:00:00"
            if not start:
                continue
            t = dt.datetime.strptime(start[:16], "%Y-%m-%d %H:%M")
            label = (s.get("config") or {}).get("type", "")
            slots.append(Slot(t.date(), t.hour * 60 + t.minute, label, _book_url(spec, vid, t.date(), party)))
    return slots


def fetch(spec: dict, days: list[dt.date], party: int, info: dict | None = None) -> list[Slot]:
    info = info if info is not None else {}
    vid = venue_id(spec)
    statuses = _calendar(vid, days, party, info)
    now = time.monotonic()
    prev = _last_status.get((vid, party), {})
    if statuses is None:
        to_check = days[:14]  # cap per-day calls when the calendar isn't usable
    else:
        to_check = [d for d in days if statuses.get(d) == "available"]
        _last_status[(vid, party)] = statuses
    slots: list[Slot] = []
    for day in to_check:
        key = (vid, party, day)
        cached = _find_cache.get(key)
        unchanged = statuses is not None and prev.get(day) == "available"
        if cached and unchanged and now - cached[0] < FIND_REFRESH_SEC:
            slots += cached[1]
            continue
        found = _find(spec, vid, day, party)
        _find_cache[key] = (now, found)
        slots += found
    return slots
