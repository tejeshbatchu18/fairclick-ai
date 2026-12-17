"""P0: optional extras or consent boxes that are ticked before the user acts."""
from __future__ import annotations

import re

from detectors import register_detector
from detectors._common import amounts_near, cand
from scanner.models import Page

ADDON_RE = re.compile(
    r"warranty|insurance|insure|protect|protection|cover\b|donat|charity|\btip\b|gift ?wrap|priority|"
    r"membership|subscri|add[- ]?on|upgrade|premium|newsletter|offers|marketing|promotion|\bsms\b|whatsapp|"
    r"assurance|guarantee|extended|express|fast[- ]track|seat selection|meal",
    re.I,
)
# Ticked-by-default boxes that are conveniences, not extras.
NEUTRAL_RE = re.compile(
    r"remember me|keep me (?:signed|logged) in|same (?:as|address)|billing address|shipping address|"
    r"save (?:this|my) (?:address|details)|show password",
    re.I,
)
FREE_RE = re.compile(r"\bfree\b|₹\s?0\b|\b0\.00\b", re.I)


@register_detector("preselected_addon", severity=2)
def detect(page: Page):
    """Ticked checkboxes for paid or optional extras, and paid radio options chosen by default."""
    out = []
    controls = [e for e in page.by_category("form_control")
                if e.tag == "input" and e.attrs.get("type", "").lower() in ("checkbox", "radio")]
    for e in controls:
        kind = e.attrs.get("type", "").lower()
        if "checked" not in e.attrs or "required" in e.attrs or "disabled" in e.attrs:
            continue
        if NEUTRAL_RE.search(e.text):
            continue
        if kind == "checkbox":
            if e.amounts and max(e.amounts) > 0:
                out.append(cand(e, "checked_addon_with_price", amounts=e.amounts))
            elif ADDON_RE.search(e.text):
                near = amounts_near(e)
                signal = "checked_addon_near_price" if near else "checked_optional_extra"
                out.append(cand(e, signal, amounts=near))
        else:
            name = e.attrs.get("name")
            if not name or not e.amounts or max(e.amounts) <= 0:
                continue
            group = [o for o in controls if o is not e and o.attrs.get("name") == name]
            cheaper = [o for o in group if FREE_RE.search(o.text) or (o.amounts and min(o.amounts) < min(e.amounts))
                       or (not o.amounts)]
            if cheaper:
                out.append(cand(e, "paid_option_preselected", amounts=e.amounts,
                                cheaper_option=cheaper[0].text))
    return out
