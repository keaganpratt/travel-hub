"""Shared helpers: config/state files, dates, and ntfy notifications."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
import yaml

ROOT = Path(__file__).resolve().parent.parent
# Personal files live in the PRIVATE repo (checked out next to the code in Actions).
# Locally, point these at your travel-hub-private clone; defaults use the public examples.
CONFIG = Path(os.getenv("HUB_CONFIG_DIR", ROOT / "examples"))
DATA = Path(os.getenv("HUB_DATA_DIR", ROOT / "data"))      # price history, deals
STATE = Path(os.getenv("HUB_STATE_DIR", ROOT / "state"))   # restaurant alert history
STATUS_FILE = Path(os.getenv("HUB_STATUS_PATH", ROOT / "STATUS.md"))

DRY_RUN = os.getenv("DRY_RUN") == "1"
# In the public repo, run logs are world-readable: print nothing about your watchlist.
PUBLIC_LOGS = os.getenv("HUB_PUBLIC_LOGS") == "1"


def log(msg: str = "", safe: bool = False) -> None:
    """Print a progress line. With HUB_PUBLIC_LOGS=1 only lines marked safe are printed."""
    if safe or not PUBLIC_LOGS:
        print(msg, flush=True)
TZ = ZoneInfo(os.getenv("HUB_TZ", "America/New_York"))
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
DOW = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


# ---------- files ----------

def load_yaml(name: str) -> dict:
    path = CONFIG / name
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_json(path: Path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, sort_keys=True, default=str)
    tmp.replace(path)


# ---------- dates & times ----------

def today() -> dt.date:
    return dt.datetime.now(TZ).date()


def to_date(v) -> dt.date:
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    return dt.date.fromisoformat(str(v).strip())


def to_minutes(v) -> int:
    """'19:30' -> 1170. YAML reads unquoted 19:30 as the int 1170 already."""
    if isinstance(v, int):
        return v
    h, m = str(v).strip().split(":")[:2]
    return int(h) * 60 + int(m)


def fmt_minutes(m: int) -> str:
    h, mm = divmod(int(m), 60)
    suffix = "AM" if h < 12 or h == 24 else "PM"
    h12 = h % 12 or 12
    return f"{h12}:{mm:02d} {suffix}"


def fmt_date(d: dt.date) -> str:
    return d.strftime("%a %b ") + str(d.day)


def expand_dates(items) -> list[dt.date]:
    """Accepts dates and 'YYYY-MM-DD..YYYY-MM-DD' ranges."""
    out: list[dt.date] = []
    for item in items or []:
        s = str(item)
        if ".." in s:
            a, b = (to_date(x) for x in s.split(".."))
            out += [a + dt.timedelta(days=i) for i in range((b - a).days + 1)]
        else:
            out.append(to_date(item))
    return out


def target_dates(spec: dict, start: dt.date) -> list[dt.date]:
    """Specific `dates`, or every day for `within_days` (open scan), filtered by `days_of_week`."""
    if spec.get("dates"):
        days = expand_dates(spec["dates"])
    else:
        n = int(spec.get("within_days", 30))
        days = [start + dt.timedelta(days=i) for i in range(n + 1)]
    if spec.get("days_of_week"):
        allowed = {DOW[str(d).strip()[:3].lower()] for d in spec["days_of_week"]}
        days = [d for d in days if d.weekday() in allowed]
    return sorted({d for d in days if d >= start})


def time_window(spec: dict) -> tuple[int, int]:
    win = spec.get("time_window") or ["00:00", "23:59"]
    return to_minutes(win[0]), to_minutes(win[1])


@dataclass(frozen=True)
class Slot:
    date: dt.date
    minutes: int
    label: str = ""
    url: str = ""

    @property
    def key(self) -> str:
        return f"{self.date}|{self.minutes}|{self.label}"


# ---------- notifications ----------

def notify(title: str, message: str, click: str | None = None,
           priority: int = 3, tags: list[str] | None = None) -> None:
    """Send a push notification via ntfy (https://ntfy.sh). Prints instead when DRY_RUN=1."""
    log(f"\n[notify] {title}\n{message}\n{click or ''}")
    topic = os.getenv("NTFY_TOPIC")
    if DRY_RUN or not topic:
        if not topic and not DRY_RUN:
            log("  (NTFY_TOPIC not set; notification not sent)", safe=True)
        return
    body = {
        "topic": topic,
        "title": title[:200],
        "message": message.encode("utf-8")[:3900].decode("utf-8", "ignore"),
        "priority": priority,
    }
    if click:
        body["click"] = click
    if tags:
        body["tags"] = tags
    headers = {}
    if os.getenv("NTFY_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['NTFY_TOKEN']}"
    server = os.getenv("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
    try:
        r = requests.post(server, json=body, headers=headers, timeout=20)
        r.raise_for_status()
    except requests.RequestException as e:
        log(f"  ntfy error: {type(e).__name__}", safe=True)


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
