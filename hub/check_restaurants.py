"""Check every active restaurant and push alerts for newly open slots.
Also sends a heads-up shortly before your dates are released, and learns release times on Resy.

Run once:      python -m hub.check_restaurants
Run as a loop: LOOP_MINUTES=55 python -m hub.check_restaurants   (checks every check_every_minutes)
DRY_RUN=1 prints alerts instead of sending them.
"""
from __future__ import annotations

import datetime as dt
import inspect
import os
import subprocess
import sys
import time
import traceback

from . import release as rel
from .common import (PUBLIC_LOGS, STATE, TZ, fmt_date, fmt_minutes, load_json, load_yaml, log,
                     notify, save_json, target_dates, time_window, today)
from .platforms import opentable, page, resy, sevenrooms

FETCHERS = {"resy": resy.fetch, "sevenrooms": sevenrooms.fetch, "opentable": opentable.fetch}
STATE_FILE = STATE / "restaurants.json"
MAX_LINES = 12
# Heavier platforms get a slower default so they don't block the cycle or get you blocked.
PLATFORM_MIN_EVERY = {"opentable": 10, "page": 10}


def check_slots(spec: dict, prev: dict) -> dict:
    name = spec["name"]
    platform = str(spec.get("platform", "resy")).lower()

    if platform == "page":
        alert, new, msg = page.check(spec, prev.get("page", {}))
        if alert:
            notify(f"🍽 {name}: booking page update", msg, click=spec["url"], priority=4,
                   tags=["fork_and_knife"])
        return {"page": new}

    if platform not in FETCHERS:
        raise RuntimeError(f"unknown platform {platform!r} (use resy, opentable, sevenrooms, page)")

    days = target_dates(spec, today())
    if not days:
        log(f"  {name}: no upcoming dates to check")
        return {"seen": []}
    lo, hi = time_window(spec)
    party = int(spec.get("party_size", 2))
    fetch = FETCHERS[platform]
    info: dict = {}
    if "info" in inspect.signature(fetch).parameters:
        raw = fetch(spec, days, party, info=info)
    else:
        raw = fetch(spec, days, party)
    wanted = set(days)
    slots = sorted({s for s in raw if s.date in wanted and lo <= s.minutes <= hi},
                   key=lambda s: (s.date, s.minutes))

    seen_before = set(prev.get("seen", []))
    new = [s for s in slots if s.key not in seen_before]
    log(f"  {name}: {len(slots)} matching slot(s), {len(new)} new"
        + (f"; booking through {info['horizon']}" if info.get("horizon") else ""))
    if new:
        lines = [f"{fmt_date(s.date)} · {fmt_minutes(s.minutes)}" + (f" · {s.label}" if s.label else "")
                 for s in new[:MAX_LINES]]
        if len(new) > MAX_LINES:
            lines.append(f"…and {len(new) - MAX_LINES} more")
        notify(f"🍽 {name}: {len(new)} new slot{'s' if len(new) != 1 else ''} for {party}",
               "\n".join(lines), click=new[0].url, priority=4, tags=["fork_and_knife"])
    # Remember only what is open now, so a slot that closes and re-opens alerts again.
    out = {"seen": sorted(s.key for s in slots)}
    out.update(track_horizon(spec, prev, info.get("horizon")))
    return out


def track_horizon(spec: dict, prev: dict, horizon: str | None) -> dict:
    """When the furthest bookable day moves forward, note the time: that's the release moment."""
    out = {k: prev[k] for k in ("horizon", "release_obs", "learned_release") if k in prev}
    if not horizon:
        return out
    prev_h = prev.get("horizon")
    out["horizon"] = horizon
    if not prev_h or horizon <= prev_h:
        return out
    now = dt.datetime.now(TZ)
    obs = prev.get("release_obs", []) + [{
        "at": now.isoformat(timespec="minutes"),
        "days_ahead": (dt.date.fromisoformat(horizon) - now.date()).days,
    }]
    out["release_obs"] = obs[-10:]
    learned = rel.learn(out["release_obs"])
    if learned and learned != prev.get("learned_release"):
        out["learned_release"] = learned
        configured = spec.get("release")
        if not configured:
            msg = f"New days appear {rel.describe(learned)}. Using this for drop reminders."
        elif (int(configured.get("days_ahead", -1)) != learned["days_ahead"]
              or abs(rel.to_minutes(configured.get("time", "0:00")) - rel.to_minutes(learned["time"])) > 15):
            msg = (f"Observed {rel.describe(learned)}, but your settings say {rel.describe(configured)}. "
                   f"Consider updating it in the editor.")
        else:
            msg = ""
        if msg:
            notify(f"📅 {spec['name']}: release pattern", msg, click=spec.get("url"), tags=["calendar"])
    return out


def run_cycle(cfg: dict, state: dict, last_checked: dict[str, float]) -> int:
    defaults = cfg.get("defaults") or {}
    every = float(defaults.get("check_every_minutes", 2))
    fail_after = int(defaults.get("failure_alert_after", 6))
    now = dt.datetime.now(TZ)
    errors = 0
    for idx, r in enumerate(cfg.get("restaurants") or [], 1):
        if r.get("active", True) is False or not r.get("name"):
            continue
        name = r["name"]
        prev = state.get(name, {})
        spec = rel.effective_spec(defaults, r, prev.get("learned_release"), today())
        entry = dict(prev)

        release = spec.get("release") or prev.get("learned_release")
        if release:
            try:
                entry["reminded"] = rel.remind(spec, release, prev.get("reminded", []), now)
            except Exception as e:
                log(f"  restaurant #{idx}: reminder error {type(e).__name__}", safe=True)

        platform = str(spec.get("platform", "resy")).lower()
        interval = float(spec.get("check_every_minutes", max(every, PLATFORM_MIN_EVERY.get(platform, 0))))
        if time.monotonic() - last_checked.get(name, -1e12) < interval * 60 - 10:
            state[name] = entry
            continue
        last_checked[name] = time.monotonic()

        try:
            entry.update(check_slots(spec, prev))
            entry["fail_streak"] = 0
        except Exception as e:
            errors += 1
            streak = int(prev.get("fail_streak", 0)) + 1
            log(f"  restaurant #{idx}: error ({type(e).__name__})", safe=True)
            log(f"  {name}: {e}")
            if not PUBLIC_LOGS:
                traceback.print_exc()
            entry["fail_streak"] = streak
            if streak == fail_after:
                notify(f"⚠️ Watcher failing: {name}",
                       f"{streak} checks in a row failed.\nLast error: {e}", priority=3,
                       tags=["warning"])
        state[name] = entry
    names = {r.get("name") for r in cfg.get("restaurants") or []}
    for k in [k for k in state if k not in names]:  # drop removed restaurants
        del state[k]
    return errors


def pull_config() -> None:
    """Pick up edits saved from the editor mid-loop (the private repo is a git checkout)."""
    repo = os.getenv("CONFIG_PULL_DIR")
    if repo:
        subprocess.run(["git", "-C", repo, "-c", "rebase.autoStash=true", "pull", "-q", "--rebase"],
                       capture_output=True, timeout=60)


def main() -> int:
    loop_minutes = float(os.getenv("LOOP_MINUTES", "0"))
    deadline = time.monotonic() + loop_minutes * 60
    state = load_json(STATE_FILE, {})
    last_checked: dict[str, float] = {}
    cycles = errors = 0
    while True:
        started = time.monotonic()
        pull_config()
        cfg = load_yaml("restaurants.yaml")
        try:
            errors += run_cycle(cfg, state, last_checked)
        except Exception as e:  # config typo etc.: keep looping, never print details publicly
            errors += 1
            log(f"cycle error ({type(e).__name__})", safe=True)
            log(str(e))
        save_json(STATE_FILE, state)
        cycles += 1
        every = float((cfg.get("defaults") or {}).get("check_every_minutes", 2)) * 60
        wake = started + every
        if wake >= deadline:
            break
        time.sleep(max(0, wake - time.monotonic()))
    log(f"done: {cycles} cycle(s), {errors} error(s)", safe=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
