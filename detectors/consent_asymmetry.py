"""P1: consent banners where accepting is easier or more prominent than refusing."""
from __future__ import annotations

import re

from detectors import register_detector
from detectors._common import cand, children_of, outermost
from scanner.models import Element, Page

CONSENT_RE = re.compile(r"cookie|consent|tracking|personal data|personali[sz]|privacy|advertising partners", re.I)
ACCEPT_RE = re.compile(r"^\W*(?:accept|agree|allow|got it|ok(?:ay)?|i understand|yes|continue|sounds good)\b", re.I)
REJECT_RE = re.compile(
    r"\b(?:reject|decline|deny|refuse|disagree|necessary only|essential only|only (?:necessary|essential)|"
    r"don'?t allow|do not allow|no,? thanks?|opt out)\b",
    re.I,
)
MANAGE_RE = re.compile(r"\b(?:manage|settings|preferences|customi[sz]e|options|more choices)\b", re.I)
FONT_RATIO = 0.8
CONTRAST_RATIO = 0.6


def _prominence(e: Element) -> tuple[bool, float, float]:
    return ("button" in e.categories, e.style.font_size_px, e.style.contrast)


def _weaker(weak: Element, strong: Element) -> list[str]:
    """Reasons `weak` is less prominent than `strong`."""
    wb, wf, wc = _prominence(weak)
    sb, sf, sc = _prominence(strong)
    reasons = []
    if sb and not wb:
        reasons.append("link_vs_button")
    if wf < sf * FONT_RATIO:
        reasons.append("smaller_font")
    if wc < sc * CONTRAST_RATIO:
        reasons.append("lower_contrast")
    return reasons


@register_detector("consent_asymmetry", severity=2)
def detect(page: Page):
    """Consent banners with no equal reject choice, or a reject choice styled weaker than accept."""
    out = []
    banners = outermost(b for b in page.by_category("banner") if CONSENT_RE.search(b.text))
    for banner in banners:
        controls = [c for c in children_of(page, banner)
                    if {"button", "link"} & set(c.categories) and c.text and len(c.text) <= 60]
        accepts = [c for c in controls if ACCEPT_RE.search(c.text) and not REJECT_RE.search(c.text)]
        if not accepts:
            continue
        accept = max(accepts, key=lambda c: (_prominence(c)[0], c.style.font_size_px))
        rejects = [c for c in controls if REJECT_RE.search(c.text)]
        manages = [c for c in controls if MANAGE_RE.search(c.text) and c not in rejects]
        if not rejects:
            out.append(cand(accept, "no_equal_reject", banner_text=banner.text[:200],
                            other_choices=[m.text for m in manages]))
            continue
        reject = max(rejects, key=lambda c: (_prominence(c)[0], c.style.font_size_px))
        reasons = _weaker(reject, accept)
        if reasons:
            out.append(cand(reject, "reject_less_prominent", reasons=reasons, accept_text=accept.text,
                            accept_font_px=accept.style.font_size_px, reject_font_px=reject.style.font_size_px,
                            accept_contrast=accept.style.contrast, reject_contrast=reject.style.contrast))
    return out
