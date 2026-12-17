"""P0 (journey): fees first shown late, and totals that grow between pages.

Product pages are not compared on totals, because the user may change the
quantity between product and cart. Fee disclosure is checked on all pages.
"""
from __future__ import annotations

import re

from detectors import register_detector
from detectors._common import FEE_RE, cand, earlier_pages, innermost, label_text, page_total
from scanner.models import Journey, Page


def _fee_key(text: str) -> str | None:
    m = FEE_RE.search(text)
    if not m:
        return None
    return (m.group(1) or m.group(2) or "").lower().split()[0][:6]


def _disclosed_before(key: str, page: Page, journey: Journey) -> bool:
    """Was this fee named on an earlier page? The word must be followed by fee/charge/cost
    (the word 'platform' alone in a footer is not a disclosure)."""
    rx = re.compile(rf"\b{re.escape(key)}\w*\s*(?:fee|fees|charges?|cost)\b", re.I)
    return any(rx.search(p.visible_text) for p in earlier_pages(page, journey))


def _fee_lines(page: Page) -> list:
    lines = [e for e in page.by_category("price")
             if e.amounts and len(e.text) <= 120 and _fee_key(label_text(e))]
    return innermost(lines)


@register_detector("drip_pricing", severity=3, scope="journey")
def detect(journey: Journey):
    """Fee lines not mentioned on any earlier page; totals rising without disclosed fees."""
    out = []
    late_fees: dict[str, list] = {}
    for i, page in enumerate(journey.pages):
        if i == 0:
            continue
        for e in _fee_lines(page):
            key = _fee_key(label_text(e)) or ""
            if max(e.amounts) <= 0 or _disclosed_before(key, page, journey):
                continue
            late_fees.setdefault(page.page_id, []).append((e, max(e.amounts)))
            out.append(cand(e, "fee_first_shown_late", page, amount=max(e.amounts), fee=key,
                            earlier_pages=[p.page_id for p in earlier_pages(page, journey)]))

    priced = [(p, page_total(p)) for p in journey.pages if p.role != "product"]
    priced = [(p, t) for p, t in priced if t is not None]
    for (prev, (_, prev_amt)), (cur, (cur_el, cur_amt)) in zip(priced, priced[1:]):
        increase = round(cur_amt - prev_amt, 2)
        if increase <= max(0.5, prev_amt * 0.001):
            continue
        undisclosed = sum(a for _, a in late_fees.get(cur.page_id, []))
        disclosed_fees = sum(max(e.amounts) for e in _fee_lines(cur)) - undisclosed
        if undisclosed == 0 and abs(increase - disclosed_fees) <= 1:
            continue  # increase fully explained by fees shown earlier in the journey
        out.append(cand(cur_el, "total_increased_across_pages", cur, from_page=prev.page_id,
                        from_amount=prev_amt, to_amount=cur_amt, increase=increase,
                        undisclosed_fees=round(undisclosed, 2)))
    return out
