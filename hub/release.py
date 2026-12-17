"""When a restaurant's reservations for a given day go live, and pre-drop reminders.

A restaurant's `release:` block in config/restaurants.yaml looks like either:
  release: {days_ahead: 30, time: "10:00"}                    # rolling: each day opens 30 days out at 10am
  release: {monthly_day: 1, months_ahead: 1, time: "12:00"}   # monthly: all of March opens Feb 1 at noon
Optional: tz (defaults to HUB_TZ), note (free text, e.g. where you found the policy).
"""
from __future__ import annotations

import datetime as dt
from collections import Counter
from zoneinfo import ZoneInfo

from .common import DOW, TZ, expand_dates, fmt_date, fmt_minutes, notify, to_minutes

REMIND_GRACE_MIN = 2  # still remind if a (delayed) run lands just after the drop


def open_time(release: dict, d: dt.date) -> dt.datetime | None:
    tz = ZoneInfo(release["tz"]) if release.get("tz") else TZ
    m = to_minutes(release.get("time", "00:00"))
    if release.get("days_ahead") is not None:
        day = d - dt.timedelta(days=int(release["days_ahead"]))
    elif release.get("monthly_day"):
        y, mo = d.year, d.month - int(release.get("months_ahead", 1))
        while mo < 1:
            mo += 12
            y -= 1
        day = dt.date(y, mo, int(release["monthly_day"]))
    else:
        return None
    return dt.datetime.combine(day, dt.time(m // 60, m % 60), tz)


def horizon_days(release: dict | None, start: dt.date) -> int | None:
    """How many days ahead (from `start`) this restaurant has released tables, per its release rule."""
    if not release:
        return None
    if release.get("days_ahead") is not None:
        return int(release["days_ahead"])
    if release.get("monthly_day"):
        months = int(release.get("months_ahead", 1)) - (0 if start.day >= int(release["monthly_day"]) else 1)
        y, mo = start.year, start.month + months + 1  # first day of the month after the last released one
        while mo > 12:
            mo -= 12
            y += 1
        return (dt.date(y, mo, 1) - dt.timedelta(days=1) - start).days
    return None


def effective_spec(defaults: dict, r: dict, learned: dict | None = None, start: dt.date | None = None) -> dict:
    """Merge defaults into a restaurant entry. With no `within_days` of its own, an any-day scan
    looks exactly as far ahead as the restaurant releases tables."""
    spec = {**defaults, **r}
    if "within_days" not in r and not r.get("dates"):
        days = horizon_days(r.get("release") or learned, start or dt.date.today())
        if days is not None:
            spec["within_days"] = days
    return spec


def describe(release: dict) -> str:
    t = fmt_minutes(to_minutes(release.get("time", "00:00")))
    if release.get("days_ahead") is not None:
        s = f"{release['days_ahead']} days ahead at {t}"
    elif release.get("monthly_day"):
        n = int(release.get("months_ahead", 1))
        s = f"day {release['monthly_day']} of each month at {t}, {n} month{'s' if n != 1 else ''} ahead"
    else:
        return "unknown"
    return s + (f" ({release['tz']})" if release.get("tz") else "")


def _candidate_dates(spec: dict, start: dt.date) -> list[dt.date]:
    if spec.get("dates"):
        days = expand_dates(spec["dates"])
    else:  # open scan: any future day could be the one that drops today
        days = [start + dt.timedelta(days=i) for i in range(400)]
    if spec.get("days_of_week"):
        allowed = {DOW[str(x).strip()[:3].lower()] for x in spec["days_of_week"]}
        days = [d for d in days if d.weekday() in allowed]
    return [d for d in days if d >= start]


def next_drops(spec: dict, release: dict, now: dt.datetime, limit: int = 3) -> list[tuple[dt.datetime, list[dt.date]]]:
    """Upcoming release moments (after now) for the dates this restaurant entry wants."""
    groups: dict[dt.datetime, list[dt.date]] = {}
    for d in _candidate_dates(spec, now.date()):
        ot = open_time(release, d)
        if ot and ot > now:
            groups.setdefault(ot, []).append(d)
    return sorted(groups.items())[:limit]


def remind(spec: dict, release: dict, prev_reminded: list[str], now: dt.datetime) -> list[str]:
    """Push a heads-up shortly before your dates open. Returns the updated reminded list."""
    lead = int(spec.get("remind_minutes", 30))  # keep >= the check interval (30 min) or it can be missed
    reminded = set(prev_reminded)
    groups: dict[dt.datetime, list[dt.date]] = {}
    for d in _candidate_dates(spec, now.date()):
        ot = open_time(release, d)
        if not ot:
            continue
        if ot - dt.timedelta(minutes=lead) <= now <= ot + dt.timedelta(minutes=REMIND_GRACE_MIN):
            groups.setdefault(ot, []).append(d)
    for ot, days in sorted(groups.items()):
        key = ot.isoformat()
        if key in reminded:
            continue
        mins = max(0, round((ot - now).total_seconds() / 60))
        when = "now" if mins == 0 else f"in {mins} min"
        listed = ", ".join(fmt_date(d) for d in days[:4]) + (f" +{len(days) - 4} more" if len(days) > 4 else "")
        notify(f"⏰ {spec['name']} opens {when}",
               f"Reservations for {listed} go live at {ot.strftime('%I:%M %p').lstrip('0')}.\n"
               f"Be logged in and ready; good tables go in seconds.",
               click=spec.get("url"), priority=5, tags=["alarm_clock"])
        reminded.add(key)
    return sorted(reminded)[-50:]


def learn(observations: list[dict]) -> dict | None:
    """Infer a rolling release pattern from times the booking horizon moved forward."""
    recent = observations[-5:]
    if len(recent) < 3:
        return None
    das = [o["days_ahead"] for o in recent]
    mins = [dt.datetime.fromisoformat(o["at"]).hour * 60 + dt.datetime.fromisoformat(o["at"]).minute
            for o in recent]
    if max(das) - min(das) > 1 or max(mins) - min(mins) > 30:
        return None
    days_ahead = Counter(das).most_common(1)[0][0]
    earliest = min(mins) // 5 * 5  # we notice a drop on the first run after it, so lean early
    return {"days_ahead": days_ahead, "time": f"{earliest // 60:02d}:{earliest % 60:02d}"}
