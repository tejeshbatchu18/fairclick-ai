"""P1: decline / opt-out controls that are tiny or low-contrast (computed from CSS).

Consent-banner controls are left to consent_asymmetry to avoid double counting.
"""
from __future__ import annotations

from detectors import register_detector
from detectors._common import MIN_CONTRAST, MIN_READABLE_PX, OPTOUT_RE, cand, inside
from scanner.models import Page

FAINT_CONTRAST = 3.0
"""Stricter than AA on purpose: flag only clearly faint controls."""
RELATIVE_FONT = 0.6


@register_detector("hidden_optout", severity=2)
def detect(page: Page):
    """Opt-out buttons/links/checkboxes under 12px or below 3:1 contrast, or far smaller than the main action."""
    out = []
    controls = [e for e in page.elements if e.visible and e.text and len(e.text) <= 80
                and {"button", "link", "form_control"} & set(e.categories)]
    banners = [b for b in page.by_category("banner")]
    primaries = [c for c in controls if "button" in c.categories and not OPTOUT_RE.search(c.text)]
    biggest = max((c.style.font_size_px for c in primaries), default=0.0)
    for e in controls:
        if not OPTOUT_RE.search(e.text) or any(inside(e, b) for b in banners):
            continue
        ev = {"font_size_px": e.style.font_size_px, "contrast": e.style.contrast,
              "min_readable_px": MIN_READABLE_PX, "aa_contrast": MIN_CONTRAST}
        if e.style.contrast < FAINT_CONTRAST:
            out.append(cand(e, "low_contrast_optout", **ev))
        elif e.style.font_size_px < MIN_READABLE_PX:
            out.append(cand(e, "tiny_optout", **ev))
        elif biggest and e.style.font_size_px < biggest * RELATIVE_FONT:
            out.append(cand(e, "optout_much_smaller_than_main_action", main_action_font_px=biggest, **ev))
    return out
