"""Generic page watcher for restaurants with their own booking page.

Modes:
  text_absent  - alert when `text` (e.g. "sold out") disappears from the page
  text_present - alert when `text` (e.g. "reservations open") appears
  changed      - alert whenever the page's text changes
Only works on pages that show their content without heavy JavaScript.
"""
from __future__ import annotations

import hashlib

import requests
from bs4 import BeautifulSoup

from ..common import UA


def page_text(spec: dict) -> str:
    r = requests.get(spec["url"], headers={"User-Agent": UA}, timeout=25)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    root = soup.select_one(spec["selector"]) if spec.get("selector") else soup
    if root is None:
        raise RuntimeError(f"selector {spec['selector']!r} not found on page")
    return " ".join(root.get_text(" ").split())


def check(spec: dict, prev: dict) -> tuple[bool, dict, str]:
    """Returns (should_alert, new_state, message)."""
    text = page_text(spec)
    mode = spec.get("mode", "text_absent")
    needle = str(spec.get("text", "")).lower()
    if mode == "changed":
        digest = hashlib.sha256(text.encode()).hexdigest()
        changed = prev.get("hash") not in (None, digest)
        return changed, {"hash": digest}, "The booking page changed"
    if not needle:
        raise RuntimeError("page watcher needs `text` for text_absent/text_present modes")
    found = needle in text.lower()
    condition = (not found) if mode == "text_absent" else found
    alert = condition and not prev.get("condition", False)
    msg = (f'"{spec["text"]}" is no longer on the page' if mode == "text_absent"
           else f'"{spec["text"]}" appeared on the page')
    return alert, {"condition": condition}, msg
