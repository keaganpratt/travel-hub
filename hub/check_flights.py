"""Daily price check for the routes you flagged in config/flights.yaml (Google Flights data via SerpApi).

Run:  python -m hub.check_flights     (DRY_RUN=1 prints alerts; EXPLORE_NOW=1 forces savings ideas)
"""
from __future__ import annotations

import datetime as dt
import os
import sys

import requests

from .common import DATA, fmt_date, load_json, load_yaml, log, notify, save_json, today

SERPAPI = "https://serpapi.com/search.json"
CABINS = {"economy": 1, "premium": 2, "premium_economy": 2, "business": 3, "first": 4}
STOPS = {"any": 0, "nonstop": 1, "0": 1, "1": 2, "2": 3}  # SerpApi: 1=nonstop, 2=<=1 stop, 3=<=2 stops
PRICES = DATA / "prices.json"
USAGE = DATA / "serpapi_usage.json"
EXPLORE_COST = 6  # searches per "ways to save" run


class Budget:
    def __init__(self, limit: int):
        self.limit = limit
        self.month = today().strftime("%Y-%m")
        self.usage = load_json(USAGE, {})

    @property
    def used(self) -> int:
        return int(self.usage.get(self.month, 0))

    def left(self) -> int:
        return self.limit - self.used

    def spend(self) -> None:
        self.usage[self.month] = self.used + 1
        save_json(USAGE, self.usage)


def search(budget: Budget, route: dict, depart: dt.date, ret: dt.date | None) -> dict | None:
    if budget.left() <= 0:
        log("  monthly search budget used up; skipping")
        return None
    key = os.getenv("SERPAPI_KEY")
    if not key:
        raise RuntimeError("SERPAPI_KEY secret is not set (see README)")
    params = {
        "engine": "google_flights",
        "departure_id": str(route["from"]).replace(" ", ""),
        "arrival_id": str(route["to"]).replace(" ", ""),
        "outbound_date": depart.isoformat(),
        "type": 1 if ret else 2,
        "adults": int(route.get("adults", 1)),
        "travel_class": CABINS.get(str(route.get("cabin", "economy")).lower(), 1),
        "stops": STOPS.get(str(route.get("max_stops", "any")).lower(), 0),
        "currency": "USD",
        "hl": "en",
        "api_key": key,
    }
    if ret:
        params["return_date"] = ret.isoformat()
    if route.get("airlines"):
        params["include_airlines"] = ",".join(route["airlines"])
    budget.spend()
    r = requests.get(SERPAPI, params=params, timeout=60)
    r.raise_for_status()
    return r.json()


def cheapest(res: dict | None) -> dict | None:
    if not res:
        return None
    options = [o for o in (res.get("best_flights") or []) + (res.get("other_flights") or [])
               if isinstance(o.get("price"), (int, float))]
    if not options:
        return None
    o = min(options, key=lambda x: x["price"])
    legs = o.get("flights") or [{}]
    return {
        "price": int(o["price"]),
        "airlines": sorted({l.get("airline", "?") for l in legs}),
        "stops": max(len(legs) - 1, 0),
        "from": (legs[0].get("departure_airport") or {}).get("id", ""),
        "to": (legs[-1].get("arrival_airport") or {}).get("id", ""),
        "depart_time": (legs[0].get("departure_airport") or {}).get("time", ""),
        "url": (res.get("search_metadata") or {}).get("google_flights_url", ""),
    }


def describe(c: dict) -> str:
    stops = "nonstop" if c["stops"] == 0 else f"{c['stops']} stop{'s' if c['stops'] > 1 else ''}"
    return f"${c['price']} · {'/'.join(c['airlines'])} · {stops} · {c['from']}→{c['to']}"


def award_line(route: dict, cash: int) -> str:
    pts = route.get("award_points")
    if not pts:
        return ""
    fees = float(route.get("award_fees", 0))
    cpp = (cash - fees) / float(pts) * 100
    return (f"\nPoints: {int(pts):,} pts + ${fees:.0f} = {cpp:.1f}¢/pt vs cash"
            f" ({'points look good' if cpp >= 1.3 else 'cash looks better'})")


def explore(budget: Budget, route: dict, d: dt.date, r: dt.date | None, base: dict) -> list[str]:
    """Try nearby dates and split one-way tickets; return the ones that save money."""
    ideas: list[tuple[int, str]] = []
    min_save = int(route.get("min_savings", 20))
    variants = [(d - dt.timedelta(1), r, "Leave a day earlier"),
                (d + dt.timedelta(1), r, "Leave a day later")]
    if r:
        variants += [(d, r - dt.timedelta(1), "Return a day earlier"),
                     (d, r + dt.timedelta(1), "Return a day later")]
    for vd, vr, label in variants:
        if vd < today() or (vr and vr <= vd):
            continue
        c = cheapest(search(budget, route, vd, vr))
        if c and base["price"] - c["price"] >= min_save:
            when = fmt_date(vd) + (f" → {fmt_date(vr)}" if vr else "")
            ideas.append((base["price"] - c["price"], f"{label} ({when}): {describe(c)}"))
    if r:
        out = cheapest(search(budget, route, d, None))
        back = cheapest(search(budget, {**route, "from": route["to"], "to": route["from"]}, r, None))
        if out and back and base["price"] - (out["price"] + back["price"]) >= min_save:
            total = out["price"] + back["price"]
            ideas.append((base["price"] - total,
                          f"Two one-ways = ${total} ({'/'.join(out['airlines'])} out, "
                          f"{'/'.join(back['airlines'])} back)"))
    first_airport = str(route["from"]).split(",")[0].strip()
    if "," in str(route["from"]) and base["from"] and base["from"] != first_airport:
        ideas.append((0, f"Cheapest option departs {base['from']}, not {first_airport}"))
    ideas.sort(key=lambda x: -x[0])
    return [f"Save ${s}: {t}" if s else t for s, t in ideas]


def main() -> int:
    cfg = load_yaml("flights.yaml")
    budget = Budget(int((cfg.get("budget") or {}).get("monthly_search_limit", 95)))
    history = load_json(PRICES, {})
    force_explore = os.getenv("EXPLORE_NOW") == "1"
    t = today()
    routes = [r for r in cfg.get("routes") or [] if r.get("active", True) is not False]
    log(f"{len(routes)} active route(s); {budget.left()} searches left this month")

    for route in routes:
        name = route["name"]
        depart = dt.date.fromisoformat(str(route["depart"]))
        ret = dt.date.fromisoformat(str(route["return"])) if route.get("return") else None
        if depart < t:
            log(f"  {name}: departure has passed; skipping")
            continue
        rec = history.setdefault(name, {"points": []})
        try:
            res = search(budget, route, depart, ret)
        except Exception as e:
            log(f"  {name}: ERROR {e}")
            continue
        c = cheapest(res)
        if not c:
            log(f"  {name}: no prices returned")
            continue
        insights = (res or {}).get("price_insights") or {}
        rec["points"] = [p for p in rec["points"] if p["date"] != t.isoformat()]
        rec["points"].append({"date": t.isoformat(), "price": c["price"],
                              "airlines": c["airlines"], "from": c["from"]})
        rec["latest"] = c
        if insights.get("typical_price_range"):
            rec["typical"] = insights["typical_price_range"]
        if insights.get("price_level"):
            rec["level"] = insights["price_level"]
        log(f"  {name}: {describe(c)}")

        # ---- alerts ----
        last = rec.get("last_alerted_price")
        pct = float(route.get("alert_change_pct", 15))
        below = route.get("alert_below")
        reasons = []
        if last is None:
            reasons.append("Now tracking this route")
        else:
            change = (c["price"] - last) / last * 100
            if abs(change) >= pct:
                arrow = "▼ Down" if change < 0 else "▲ Up"
                reasons.append(f"{arrow} {abs(change):.0f}% since last alert (${last})")
        if below and c["price"] <= int(below) and (last is None or last > int(below) or c["price"] < last):
            reasons.append(f"Below your ${below} target")
        if reasons:
            msg = describe(c)
            if rec.get("typical"):
                lo, hi = rec["typical"][:2]
                msg += f"\nGoogle's typical range: ${lo}–${hi} (price is {rec.get('level', '?')})"
            msg += award_line(route, c["price"])
            msg += "\n" + "\n".join(reasons)
            down = any("Down" in x or "Below" in x for x in reasons)
            notify(f"✈️ {name}: ${c['price']}", msg, click=c["url"] or None,
                   priority=4 if down else 3, tags=["airplane"])
            rec["last_alerted_price"] = c["price"]

        # ---- ways to save (weekly, budget permitting) ----
        last_explore = rec.get("last_explore")
        due = force_explore or (route.get("explore", True) and (
            not last_explore or (t - dt.date.fromisoformat(last_explore)).days >= 7))
        if due and budget.left() >= EXPLORE_COST:
            ideas = explore(budget, route, depart, ret, c)
            rec["last_explore"] = t.isoformat()
            rec["ideas"] = ideas
            if ideas:
                notify(f"💡 {name}: ways to save", "\n".join(ideas[:6]),
                       click=c["url"] or None, tags=["bulb"])
        elif due:
            log(f"  {name}: skipping savings ideas (only {budget.left()} searches left)")

    save_json(PRICES, history)
    log(f"done; {budget.used} searches used this month", safe=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
