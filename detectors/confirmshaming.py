"""P0: decline options worded to make the user feel foolish or guilty."""
from __future__ import annotations

import re

from detectors import register_detector
from detectors._common import DECLINE_START_RE, cand
from scanner.models import Page

SHAME_RE = re.compile(
    r"\b(?:don'?t|do not|never)\s+(?:want|like|need|care\s+about|deserve)\b[^.]{0,40}?"
    r"\b(?:sav|free|deal|discount|offer|protect|safe|secur|health|smart|better|money|win|reward|benefit|cashback|perk|best)"
    r"|\bhate\b|\bstupid\b|\bdumb\b|\bmiss(?:ing)? out\b|\bpay (?:full|more|extra)\b|\brather pay\b|\blike paying\b"
    r"|\bfull price\b|\b(?:stay|remain) (?:unprotected|at risk|uninformed|broke)\b|\bunprotected\b"
    r"|\btake (?:the|my) (?:risk|chances)\b|\bnot smart\b|\bi'?m (?:fine|ok|okay) (?:with )?(?:losing|overpaying|paying more)\b"
    r"|\bboring\b|\bwaste money\b|\bi don'?t care\b",
    re.I,
)


@register_detector("confirmshaming", severity=2)
def detect(page: Page):
    """Buttons, links or opt-out labels that start as a refusal and add guilt wording."""
    out = []
    for e in page.elements:
        if not e.visible or not e.text or len(e.text) > 140:
            continue
        if not ({"button", "link", "form_control"} & set(e.categories)) and e.attrs.get("role") != "button":
            continue
        shame = SHAME_RE.search(e.text)
        if shame and DECLINE_START_RE.search(e.text):
            out.append(cand(e, "guilt_wording_on_decline", phrase=shame.group(0)))
    return out
