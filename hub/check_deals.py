"""Daily scan of points/travel-deal feeds for promos that match your airlines and routes.

Run:  python -m hub.check_deals     (DRY_RUN=1 to print instead of notifying)
"""
from __future__ import annotations

import calendar
import datetime as dt
import re
import sys

import feedparser
import requests

from . import inbox
from .common import DATA, UA, load_json, load_yaml, log, notify, save_json

SEEN = DATA / "deals_seen.json"
RECENT = DATA / "deals.json"


def _rx(terms, case_sensitive=False):
    terms = [t for t in terms if str(t).strip()]
    if not terms:
        return None
    parts = []
    for t in terms:
        t = str(t)
        left = r"(?<![A-Za-z0-9])" if t[:1].isalnum() else ""
        right = r"(?![A-Za-z0-9])" if t[-1:].isalnum() else ""
        parts.append(left + re.escape(t) + right)
    return re.compile("|".join(parts), 0 if case_sensitive else re.I)


def route_terms() -> tuple[list[str], list[str]]:
    """Airport codes and airline codes from config/flights.yaml, so deals match your routes."""
    codes, airlines = set(), set()
    for r in load_yaml("flights.yaml").get("routes") or []:
        if r.get("active", True) is False:
            continue
        for k in ("from", "to"):
            codes.update(c.strip().upper() for c in str(r.get(k, "")).split(",") if c.strip())
        airlines.update(r.get("airlines") or [])
    return sorted(codes), sorted(airlines)


def main() -> int:
    cfg = load_yaml("deals.yaml")
    lookback = dt.timedelta(days=int(cfg.get("lookback_days", 3)))
    codes, _ = route_terms()
    airline_rx = _rx(cfg.get("airlines") or [])
    place_rx = _rx(cfg.get("places") or [])
    code_rx = _rx(codes, case_sensitive=True)
    keyword_rx = _rx(cfg.get("keywords") or [])
    always_rx = _rx(cfg.get("always_include") or [])

    seen = set(load_json(SEEN, []))
    recent = load_json(RECENT, [])
    now = dt.datetime.now(dt.timezone.utc)
    hits = []
    for feed_url in cfg.get("feeds") or []:
        try:
            r = requests.get(feed_url, headers={"User-Agent": UA}, timeout=30)
            r.raise_for_status()
            feed = feedparser.parse(r.content)
        except Exception as e:
            log(f"  feed failed {feed_url}: {e}")
            continue
        source = (feed.feed.get("title") or feed_url).strip()
        for e in feed.entries:
            link = e.get("link")
            if not link or link in seen:
                continue
            ts = e.get("published_parsed") or e.get("updated_parsed")
            published = (dt.datetime.fromtimestamp(calendar.timegm(ts), dt.timezone.utc)
                         if ts else now)
            if now - published > lookback:
                continue
            title = e.get("title", "")
            summary = re.sub(r"<[^>]+>", " ", e.get("summary", ""))[:1500]
            text = f"{title} {summary}"
            matched = []
            for rx in (airline_rx, place_rx, code_rx):
                if rx:
                    matched += [m.group(0) for m in rx.finditer(text)]
            kw = keyword_rx.search(text) if keyword_rx else None
            always = always_rx.search(text) if always_rx else None
            seen.add(link)
            if (matched and kw) or always:
                tags = sorted({m for m in matched}, key=str.lower)[:5]
                hits.append({"title": title, "link": link, "source": source,
                             "date": published.date().isoformat(), "matched": tags})
        log(f"  {source}: scanned {len(feed.entries)} entries")

    # ---- newsletters in the hub's own inbox ----
    if inbox.configured():
        trusted = [s.lower() for s in cfg.get("inbox_trusted_senders") or []]
        try:
            msgs = inbox.fetch((now - lookback).date())
        except Exception as e:
            msgs = []
            log(f"  inbox failed: {e}")
        for m in msgs:
            if m["id"] in seen:
                continue
            seen.add(m["id"])
            text = f"{m['subject']} {m['sender']} {m['text']}"
            matched = []
            for rx in (airline_rx, place_rx, code_rx):
                if rx:
                    matched += [x.group(0) for x in rx.finditer(text)]
            kw = keyword_rx.search(text) if keyword_rx else None
            always = always_rx.search(text) if always_rx else None
            is_trusted = any(t in m["sender_addr"].lower() for t in trusted)
            if (kw and (matched or is_trusted)) or always:
                hits.append({"title": m["subject"], "link": m["link"], "source": f"📧 {m['sender']}",
                             "date": m["date"], "matched": sorted(set(matched), key=str.lower)[:5]})
        log(f"  inbox: scanned {len(msgs)} message(s)")

    if hits:
        lines = [f"• {h['title']}" + (f"  [{', '.join(h['matched'])}]" if h["matched"] else "")
                 for h in hits[:8]]
        if len(hits) > 8:
            lines.append(f"…and {len(hits) - 8} more in STATUS.md")
        notify(f"🏷 {len(hits)} travel deal{'s' if len(hits) != 1 else ''} for you",
               "\n".join(lines), click=hits[0]["link"], tags=["label"])
    recent = (hits + recent)[:60]
    save_json(RECENT, recent)
    save_json(SEEN, sorted(seen)[-3000:])
    log(f"done; {len(hits)} matching deal(s)", safe=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
