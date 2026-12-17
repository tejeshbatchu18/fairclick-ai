"""P2 (journey): re-scan timer consistency.

Needs two snapshots of the same page (scanner.ingest.ingest_rescan or
rescan_url). A countdown that has not run down by about the elapsed time,
or whose deadline attribute moved, becomes a candidate.
"""
from __future__ import annotations

import re

from detectors import register_detector
from detectors._common import CLOCK_RE, cand
from scanner.models import Journey

HMS_RE = re.compile(r"\b(\d{1,2}):(\d{2}):(\d{2})\b")
UNITS_RE = re.compile(r"(\d+)\s*(h|hrs?|hours?|m|mins?|minutes?|s|secs?|seconds?)\b", re.I)
DEADLINE_ATTR_RE = re.compile(r"^data-(?:deadline|end|ends|expires?|expiry|countdown|until)", re.I)


def remaining_seconds(text: str) -> int | None:
    """Seconds shown by a countdown ('01:02:03', '2h 15m', '45 mins left'); None if not a clock."""
    m = HMS_RE.search(text)
    if m:
        h, mi, s = (int(g) for g in m.groups())
        return h * 3600 + mi * 60 + s
    if not CLOCK_RE.search(text):
        return None
    total, found = 0, False
    for n, unit in UNITS_RE.findall(text):
        u = unit.lower()[0]
        total += int(n) * (3600 if u == "h" else 60 if u == "m" else 1)
        found = True
    return total if found else None


@register_detector("countdown_reset", severity=2, scope="journey")
def detect(journey: Journey):
    """Compare countdowns between two snapshots of the same page."""
    out = []
    for later in journey.pages:
        if not later.snapshot_of or not later.seconds_after:
            continue
        earlier = journey.page(later.snapshot_of)
        if earlier is None:
            continue
        elapsed = later.seconds_after
        before = {e.selector: e for e in earlier.elements if e.visible}
        for e in later.elements:
            old = before.get(e.selector)
            if not e.visible or old is None:
                continue
            for k, v in e.attrs.items():
                if DEADLINE_ATTR_RE.match(k) and old.attrs.get(k) not in (None, v):
                    out.append(cand(e, "deadline_moved", later, attribute=k, before=old.attrs[k], after=v))
            now_s, then_s = remaining_seconds(e.text), remaining_seconds(old.text)
            if now_s is None or then_s is None:
                continue
            expected = max(then_s - elapsed, 0)
            tolerance = max(5.0, 0.2 * elapsed)
            if now_s > expected + tolerance:
                out.append(cand(e, "countdown_did_not_run_down", later, before_seconds=then_s,
                                after_seconds=now_s, elapsed_seconds=round(elapsed, 1),
                                expected_seconds=round(expected, 1)))
    return out
