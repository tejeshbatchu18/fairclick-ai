"""P1: low-stock and live-activity claims ('Only 2 left', '14 people viewing')."""
from __future__ import annotations

import re

from detectors import register_detector
from detectors._common import cand, innermost
from scanner.models import Page

LOW_STOCK_RE = re.compile(
    r"\bonly \d+ (?:left|remaining|available|in stock|seats? left|rooms? left)\b|\b\d+ (?:left|remaining) in stock\b|"
    r"\b(?:few|last) (?:items?|units?|pieces?|seats?|rooms?|tickets?) left\b|\balmost (?:gone|sold out)\b|"
    r"\bselling (?:fast|out)\b|\bhigh demand\b|\blow stock\b|\blimited stock\b|\bonly a few left\b|"
    r"\blast \d+ (?:items?|units?|seats?|rooms?|tickets?)\b",
    re.I,
)
ACTIVITY_RE = re.compile(
    r"\b\d[\d,]* (?:people|others|users|customers|shoppers|travell?ers|buyers)\b[^.]{0,30}?"
    r"\b(?:viewing|looking|watching|bought|purchased|booked|ordered|have (?:this|it) in (?:their )?(?:cart|basket)|"
    r"are (?:also )?interested|added (?:this|it) to)\b"
    r"|\b\d[\d,]* (?:bought|sold|booked|purchased|ordered)\b[^.]{0,20}?\b(?:in the )?(?:last|past) \d*\s?(?:hour|hours|minutes?|day)",
    re.I,
)
STOCK_BADGE_RE = re.compile(r"^\W*(?:only\s+)?\d{1,3}\s+(?:left|remaining)\W*$", re.I)
"""A bare badge such as "7 left" next to a cart item (seen on a live Indian fashion site)."""
PURCHASE_LIMIT_RE = re.compile(r"\b(?:per|each) (?:customer|order|person|household|account)\b", re.I)


@register_detector("fake_scarcity", severity=1)
def detect(page: Page):
    """Stock-level and 'others are buying' claims. Purchase limits are not flagged."""
    out = []
    els = [e for e in page.elements if e.visible and e.text and len(e.text) <= 200
           and "form_control" not in e.categories]
    found = {}
    for e in els:
        if PURCHASE_LIMIT_RE.search(e.text):
            continue
        m = LOW_STOCK_RE.search(e.text) or STOCK_BADGE_RE.search(e.text)
        if m:
            found[e.element_id] = (e, "low_stock_claim", m.group(0))
            continue
        m = ACTIVITY_RE.search(e.text)
        if m:
            found[e.element_id] = (e, "activity_claim", m.group(0))
    keep = {e.element_id for e in innermost(v[0] for v in found.values())}
    for eid, (e, sig, phrase) in found.items():
        if eid in keep:
            out.append(cand(e, sig, phrase=phrase))
    return out
