"""P1 (journey): the item or price that reaches the cart differs from what was advertised."""
from __future__ import annotations

import re

from detectors import register_detector
from detectors._common import advertised_price, cand, innermost, name_tokens, overlap, product_title, quantity
from scanner.models import Journey

SUBSTITUTE_RE = re.compile(
    r"\b(?:replaced|substituted|switched) (?:with|by)\b|\bsimilar item\b|\balternative (?:item|product)\b|"
    r"\bno longer available\b[^.]{0,60}\b(?:added|replaced|instead)\b|\binstead of\b",
    re.I,
)
TOLERANCE = 0.005
MATCH = 0.6


@register_detector("bait_and_switch", severity=3, scope="journey")
def detect(journey: Journey):
    """Cart line for the advertised product at a higher unit price; substitution notices in the cart."""
    out = []
    product = next(iter(journey.by_role("product")), None)
    title = name_tokens(product_title(product)) if product else set()
    ad = advertised_price(product) if product else None
    for page in journey.pages:
        if page is product:
            continue
        lines = innermost(page.by_category("line_item"))
        for e in page.elements:
            if e.visible and e.text and len(e.text) <= 200 and SUBSTITUTE_RE.search(e.text):
                out.append(cand(e, "item_substituted", page))
        if not ad or not title:
            continue
        ad_el, ad_amount = ad
        for e in lines:
            if not e.amounts or overlap(name_tokens(e.text), title) < MATCH:
                continue
            qty = quantity(e.text)
            unit_prices = [a / qty for a in e.amounts] + list(e.amounts)
            if any(abs(u - ad_amount) <= ad_amount * TOLERANCE for u in unit_prices):
                continue
            if min(e.amounts) > ad_amount * (1 + TOLERANCE):
                out.append(cand(e, "cart_price_higher_than_advertised", page, advertised=ad_amount,
                                advertised_on=product.page_id, advertised_text=ad_el.text,
                                cart_amounts=e.amounts, quantity=qty))
    return out
