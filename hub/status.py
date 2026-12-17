"""Writes STATUS.md: a one-page view of your watchlists, price history and recent deals."""
from __future__ import annotations

import datetime as dt
import sys

from . import release as rel
from .common import DATA, STATUS_FILE, TZ, fmt_date, load_json, load_yaml, log, today

SPARK = "▁▂▃▄▅▆▇█"


def spark(values: list[int]) -> str:
    if len(values) < 2:
        return ""
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1
    return "".join(SPARK[int((v - lo) / span * (len(SPARK) - 1))] for v in values[-30:])


def main() -> int:
    out = [f"# Travel hub status", f"_Updated {today():%a %b %d, %Y}_", ""]

    rcfg = load_yaml("restaurants.yaml")
    d = rcfg.get("defaults") or {}
    out += ["## 🍽 Restaurant watchlist", "",
            "| Restaurant | Platform | Days | Time | Party | New tables released | Next drop for your dates |",
            "|---|---|---|---|---|---|---|"]
    now = dt.datetime.now(TZ)
    for r in rcfg.get("restaurants") or []:
        if r.get("active", True) is False:
            continue
        s = rel.effective_spec(d, r, start=today())
        days = (", ".join(str(x) for x in s["dates"]) if s.get("dates")
                else f"any day, next {s.get('within_days', 30)}d"
                     + (" (matches release)" if "within_days" not in r and s.get("release") else ""))
        if s.get("days_of_week"):
            days += f" ({'/'.join(s['days_of_week'])})"
        win = s.get("time_window") or ["any", ""]
        tw = f"{win[0]}–{win[1]}" if s.get("time_window") else "any"
        rls, nxt = "unknown", ""
        if s.get("release"):
            rls = rel.describe(s["release"])
            drops = rel.next_drops(s, s["release"], now, limit=1)
            if drops:
                ot, ds = drops[0]
                nxt = (f"{ot:%a %b %d, %I:%M %p} → " + ", ".join(fmt_date(x) for x in ds[:3])
                       + (" …" if len(ds) > 3 else ""))
        out.append(f"| {s['name']} | {s.get('platform', 'resy')} | {days} | {tw} | "
                   f"{s.get('party_size', 2) if s.get('platform') != 'page' else '—'} | {rls} | {nxt} |")

    prices = load_json(DATA / "prices.json", {})
    usage = load_json(DATA / "serpapi_usage.json", {})
    limit = (load_yaml("flights.yaml").get("budget") or {}).get("monthly_search_limit", 95)
    out += ["", "## ✈️ Flight routes",
            f"_Searches used this month: {usage.get(today().strftime('%Y-%m'), 0)}/{limit}_", "",
            "| Route | Latest | Low | High | Typical | Trend (30d) |", "|---|---|---|---|---|---|"]
    for name, rec in prices.items():
        pts = [p["price"] for p in rec.get("points", [])]
        if not pts:
            continue
        latest = rec.get("latest", {})
        typ = rec.get("typical")
        typ_s = f"${typ[0]}–${typ[1]}" if typ and len(typ) >= 2 else ""
        out.append(f"| {name} | ${pts[-1]} {'/'.join(latest.get('airlines', []))} | ${min(pts)} | "
                   f"${max(pts)} | {typ_s} | {spark(pts)} |")
    ideas = [(n, r["ideas"]) for n, r in prices.items() if r.get("ideas")]
    if ideas:
        out += ["", "### 💡 Ways to save (latest weekly check)"]
        for n, lst in ideas:
            out.append(f"**{n}**")
            out += [f"- {i}" for i in lst]

    deals = load_json(DATA / "deals.json", [])
    out += ["", "## 🏷 Recent matching deals", ""]
    if not deals:
        out.append("_None yet._")
    for h in deals[:25]:
        tag = f" — _{', '.join(h['matched'])}_" if h.get("matched") else ""
        out.append(f"- {h['date']} · [{h['title']}]({h['link']}) ({h['source']}){tag}")

    STATUS_FILE.write_text("\n".join(out) + "\n", encoding="utf-8")
    log("wrote STATUS.md", safe=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
