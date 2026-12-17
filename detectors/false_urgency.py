"""P0: countdowns and pressure wording without a stated, fixed deadline."""
from __future__ import annotations

import re

from detectors import register_detector
from detectors._common import CLOCK_RE, DATE_RE, cand, outermost
from scanner.dom import TIMER_ATTR_RE
from scanner.models import Page

URGENCY_RE = re.compile(
    r"\bhurry\b|\blast chance\b|\blimited[- ]time\b|\b(?:offer|sale|deal|price|discount)?\s*ends? (?:in|soon|tonight|today)\b|"
    r"\bexpires? (?:in|soon|today|tonight)\b|\bonly today\b|\btoday only\b|\bdeal of the (?:hour|minute)\b|"
    r"\bact (?:now|fast)\b|\bdon'?t miss (?:out|this)\b|\bbefore it'?s gone\b|\bprice (?:goes|will go) up\b|"
    r"\bgoing fast\b|\bnow or never\b",
    re.I,
)
# Delivery cut-offs ("order within 2h 10m to get it tomorrow") are usually real logistics.
DELIVERY_RE = re.compile(r"\b(?:deliver\w*|dispatch\w*|ship(?:s|ped|ping)?|arriv\w*|get it by|same[- ]day)\b", re.I)


def _attr_timer(e) -> bool:
    blob = " ".join([e.attrs.get("id", ""), e.attrs.get("class", "")] +
                    [f"{k} {v}" for k, v in e.attrs.items() if k.startswith("data-")])
    return bool(TIMER_ATTR_RE.search(blob))


@register_detector("false_urgency", severity=2)
def detect(page: Page):
    """Countdown timers, and urgency wording that names no fixed date."""
    hits: dict[str, tuple] = {}
    for e in page.elements:
        if not e.visible or not e.text or len(e.text) > 240:
            continue
        clock = CLOCK_RE.search(e.text)
        urgent = URGENCY_RE.search(e.text)
        if clock and (urgent or _attr_timer(e) or "timer" in e.categories):
            if DELIVERY_RE.search(e.text) and not urgent:
                continue
            deadline = next((v for k, v in e.attrs.items() if k.startswith("data-") and DATE_RE.search(v)), None)
            hits[e.element_id] = (e, "countdown_timer", {"clock": clock.group(0), "data_deadline": deadline})
        elif urgent and not DATE_RE.search(e.text):
            hits[e.element_id] = (e, "urgency_wording", {"phrase": urgent.group(0).strip()})
    # Keep the whole timer unit (e.g. the .countdown div), not each of its spans.
    keep = {e.element_id for e in outermost(h[0] for h in hits.values())}
    return [cand(e, sig, **ev) for eid, (e, sig, ev) in hits.items() if eid in keep]
