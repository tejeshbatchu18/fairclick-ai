"""P1: checkout that requires an account with no guest option, or asks for unrelated personal data."""
from __future__ import annotations

import re

from detectors import register_detector
from detectors._common import cand
from scanner.models import Page

CHECKOUT_RE = re.compile(r"\b(?:checkout|check out|place (?:your )?order|pay now|proceed to pay|buy now|payment|order summary)\b", re.I)
GUEST_RE = re.compile(
    r"\bguest\b|\bwithout (?:an |creating an )?account\b|\bwithout sign(?:ing)? ?(?:up|in)\b|\bskip (?:sign|log)",
    re.I,
)
ACCOUNT_RE = re.compile(r"\b(?:create (?:an |your )?account|sign up|register|create (?:a )?password|choose a password)\b", re.I)
UNNEEDED_RE = re.compile(
    r"\bdate of birth\b|\bdob\b|\bbirthday\b|\bgender\b|\bmarital\b|\baadh?aar\b|\bpan (?:card|number|no)\b|"
    r"\bmother'?s maiden\b|\bannual income\b|\bincome\b|\boccupation\b|\breligion\b|\bcaste\b",
    re.I,
)
OPTIONAL_RE = re.compile(r"\(optional\)|\boptional\b", re.I)


def _required(e) -> bool:
    return ("required" in e.attrs or e.attrs.get("aria-required", "").lower() == "true"
            or e.text.rstrip().endswith("*")) and not OPTIONAL_RE.search(e.text)


@register_detector("forced_account", severity=1)
def detect(page: Page):
    """On checkout-like pages: required password/account with no guest path; required personal data
    unrelated to delivering the order."""
    if page.role not in ("checkout", "cart") and not CHECKOUT_RE.search(page.visible_text):
        return []
    out = []
    controls = page.by_category("form_control")
    guest = bool(GUEST_RE.search(page.visible_text))
    if not guest:
        passwords = [c for c in controls if c.attrs.get("type", "").lower() == "password" and _required(c)]
        if passwords:
            out.append(cand(passwords[0], "account_required_no_guest"))
        elif not passwords:
            forced = [e for e in page.elements if e.visible and e.text and len(e.text) <= 160
                      and ACCOUNT_RE.search(e.text) and re.search(r"\bto (?:continue|checkout|check out|place|order|buy)\b",
                                                                   e.text, re.I)]
            if forced:
                out.append(cand(forced[0], "account_required_no_guest"))
    for c in controls:
        m = UNNEEDED_RE.search(c.text)
        if m and _required(c):
            out.append(cand(c, "unnecessary_required_field", field=m.group(0)))
    return out
