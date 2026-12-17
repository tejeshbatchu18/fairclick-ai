"""P0: trials that turn into paid plans, buried renewal terms, and hard cancellation."""
from __future__ import annotations

import re

from detectors import register_detector
from detectors._common import cand, innermost, is_small_or_faint
from scanner.dom import CANCEL_TEXT_RE
from scanner.models import Page

TRIAL_RE = re.compile(
    r"\bfree trial\b|\btrial (?:period|month)\b|\b\d+[- ]day trial\b|\btry (?:it )?(?:free|for free)\b|"
    r"\bfirst (?:month|\d+ days?) (?:free|for ₹\s?1)\b|\b₹\s?1 (?:for|trial)\b",
    re.I,
)
RENEW_RE = re.compile(
    r"\bauto-?renew|\brenews?\b|\brecurring\b|\bbilled (?:monthly|annually|yearly|every)\b|\bthen ₹|\bthereafter\b|"
    r"\bper month\b|/\s?mo(?:nth)?\b|\bper year\b|/\s?yr\b|\bautomatically (?:charge|convert|continue|bill)|\bunless (?:you )?cancel",
    re.I,
)
FRICTION_RE = re.compile(
    r"\bcancel\w*\b[^.]{0,80}?\b(?:call|phone|ring|telephone|e-?mail|write to|by post|letter|visit|in person|"
    r"contact (?:our )?(?:support|customer|us|care)|chat with|helpline|office hours|business hours|toll[- ]free)\b"
    r"|\b(?:call|phone|e-?mail|write to)\b[^.]{0,60}?\bto cancel\b",
    re.I,
)
EASY_CANCEL_RE = re.compile(
    r"\bcancel (?:any ?time|online|in (?:one|1)[- ]click)\b[^.]{0,60}?\b(?:online|account|settings|app|click|tap)\b|"
    r"\bone[- ]click cancel",
    re.I,
)


@register_detector("subscription_trap", severity=3)
def detect(page: Page):
    """Cancel-by-contact wording, renewal/cancel terms in tiny or faint text, and trials
    that auto-convert when cancelling is hard, buried or not explained."""
    out, seen = [], set()
    texts = [e for e in page.elements if e.visible and e.text and len(e.text) <= 400]

    friction = innermost(e for e in texts if FRICTION_RE.search(e.text))
    for e in friction:
        out.append(cand(e, "cancel_requires_contact"))
        seen.add(e.element_id)

    buried = innermost(e for e in texts if (RENEW_RE.search(e.text) or TRIAL_RE.search(e.text)
                                            or CANCEL_TEXT_RE.search(e.text)) and is_small_or_faint(e)
                       and "button" not in e.categories)
    for e in buried:
        if e.element_id in seen:
            continue
        out.append(cand(e, "subscription_terms_buried", font_size_px=e.style.font_size_px,
                        contrast=e.style.contrast))
        seen.add(e.element_id)

    easy = bool(EASY_CANCEL_RE.search(page.visible_text))
    any_cancel_info = bool(CANCEL_TEXT_RE.search(page.visible_text))
    hard = bool(friction or buried) or not any_cancel_info
    if easy or not hard:
        return out
    for e in innermost(e for e in texts if TRIAL_RE.search(e.text) and RENEW_RE.search(e.text)):
        if e.element_id not in seen:
            out.append(cand(e, "trial_converts_to_paid", cancel_info_on_page=any_cancel_info))
    return out
