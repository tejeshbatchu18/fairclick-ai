"""P0 (journey): cart items the user did not choose.

With a product page in the journey, each cart line is matched against the
product title and the product page's add-on controls:
- matches the title -> the user's item;
- matches an add-on that was ticked by default -> candidate;
- matches an add-on the user had to tick -> fine;
- matches nothing offered on the product page -> candidate.
Without a product page, only explicit "added for you" markers are used.
"""
from __future__ import annotations

import re

from detectors import register_detector
from detectors._common import NON_ITEM_RE, cand, innermost, name_tokens, overlap, product_title
from scanner.models import Journey

AUTO_ADDED_RE = re.compile(
    r"\b(?:we(?:'ve| have) added|added (?:for you|automatically|by us)|automatically added|auto-?added|"
    r"included for your (?:protection|convenience))\b",
    re.I,
)
AUTO_ATTR_RE = re.compile(r"auto-?add|added-by-(?:system|default)|preselected|pre-added", re.I)
MATCH = 0.6


@register_detector("basket_sneaking", severity=3, scope="journey")
def detect(journey: Journey):
    """Cart lines that come from a pre-ticked add-on or were never offered to the user."""
    out = []
    product = next(iter(journey.by_role("product")), None)
    title = name_tokens(product_title(product)) if product else set()
    controls = []
    if product:
        controls = [(c, name_tokens(c.text)) for c in product.by_category("form_control", visible_only=False)
                    if c.attrs.get("type", "").lower() in ("checkbox", "radio")]
    product_words = name_tokens(product.visible_text) if product else set()

    for page in journey.pages:
        if page.role not in ("cart", "checkout", "page") or page is product:
            continue
        for e in innermost(page.by_category("line_item")):
            attr_blob = " ".join(f"{k} {v}" for k, v in e.attrs.items())
            if AUTO_ADDED_RE.search(e.text) or AUTO_ADDED_RE.search(e.context) or AUTO_ATTR_RE.search(attr_blob):
                out.append(cand(e, "auto_added_marker", page))
                continue
            if not product or NON_ITEM_RE.search(e.text):
                continue
            words = name_tokens(e.text)
            if not words or (title and overlap(words, title) >= MATCH):
                continue
            best = max(controls, key=lambda ct: overlap(words, ct[1]), default=None)
            if best and overlap(words, best[1]) >= MATCH:
                if "checked" in best[0].attrs:
                    out.append(cand(e, "item_from_preselected_addon", page, addon_label=best[0].text,
                                    addon_page=product.page_id))
                continue
            if overlap(words, product_words) >= MATCH:
                continue  # mentioned on the product page; treat as offered
            out.append(cand(e, "item_not_offered_on_product_page", page, product_page=product.page_id))
    return out
