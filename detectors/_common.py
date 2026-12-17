"""Shared helpers and word lists for detectors (underscore: not a plug-in).

Regexes here describe wording and structure only. A match makes a
*candidate* for review; it is never a verdict.
"""
from __future__ import annotations

import re
from typing import Iterable, Optional

from detectors._registry import Candidate
from scanner.dom import PRICE_RE, parse_amounts
from scanner.models import Element, Journey, Page, normalize_text

# ------------------------------------------------------------------ wording
DATE_RE = re.compile(
    r"\b\d{1,2}(?:st|nd|rd|th)?\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?,?(?:\s+\d{4})?\b"
    r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?\b"
    r"|\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\b",
    re.I,
)
CLOCK_RE = re.compile(
    r"\b\d{1,2}:\d{2}:\d{2}\b"
    r"|\b\d{1,2}\s*h(?:rs?|ours?)?\s*:?\s*\d{1,2}\s*m(?:ins?|inutes?)?(?:\s*:?\s*\d{1,2}\s*s(?:ecs?|econds?)?)?\b"
    r"|\b\d+\s*(?:mins?|minutes?|secs?|seconds?)\s+(?:left|remaining)\b",
    re.I,
)
FEE_RE = re.compile(
    r"\b(convenience|service|handling|platform|booking|processing|packag(?:ing|e)|payment|surge|"
    r"small[- ]order|transaction|admin(?:istrative)?|delivery|shipping|cart)\s*(?:fee|fees|charges?|cost)\b"
    r"|\b(surcharge)\b",
    re.I,
)
TOTAL_RE = re.compile(r"\b(grand total|order total|total payable|amount payable|total amount|you pay|to pay|total)\b", re.I)
SUBTOTAL_RE = re.compile(r"\bsub-?\s?total\b", re.I)
NON_ITEM_RE = re.compile(
    r"\b(sub-?\s?total|total|tax|gst|vat|discount|coupon|savings?|you save|shipping|delivery|fee|charges?|surcharge)\b",
    re.I,
)
DECLINE_START_RE = re.compile(
    r"^\W*(?:no\b|nope\b|nah\b|not now|not interested|skip|maybe later|i'?ll pass|i'?ll skip|i don'?t|i do not|"
    r"i'?m not|i am not|continue without|decline|i'?d rather|i prefer|i like paying|i'?ll (?:stay|pay|risk|miss|take|keep))",
    re.I,
)
OPTOUT_RE = re.compile(
    r"\b(no,? thanks?|no thank you|skip|decline|reject(?: all)?|unsubscribe|opt[- ]?out|cancel(?: subscription| membership| order)?|"
    r"not now|continue without|i don'?t want|necessary only|essential only|only (?:necessary|essential)|remove|deny|refuse)\b",
    re.I,
)
QTY_RE = re.compile(r"\b(?:qty|quantity)\s*[:\-]?\s*(\d+)\b|(?:\bx|×)\s?(\d+)\b|\b(\d+)\s?(?:x|×)\s", re.I)
STOPWORDS = {
    "the", "and", "for", "with", "your", "you", "our", "this", "that", "from", "per", "inc", "incl",
    "qty", "quantity", "remove", "each", "item", "items", "add", "added", "rs", "inr", "plus", "free",
}

MIN_READABLE_PX = 12.0
MIN_CONTRAST = 4.5
"""WCAG AA contrast for normal text."""


# ------------------------------------------------------------------ candidates
def cand(e: Element, signal: str, page: Optional[Page] = None, **evidence) -> Candidate:
    """Build a Candidate from an element. Pass `page` for journey-scope detectors."""
    c = Candidate(e.element_id, e.selector, e.text, signal, e.context, evidence=dict(evidence))
    if page is not None:
        c.page_id = page.page_id
    return c


def innermost(elements: Iterable[Element]) -> list[Element]:
    """Drop elements that are ancestors of another element in the set (keeps the most specific)."""
    els = list(elements)
    ids = {id(e.node) for e in els if e.node is not None}
    ancestors: set[int] = set()
    for e in els:
        if e.node is None:
            continue
        for p in e.node.parents:
            if id(p) in ids:
                ancestors.add(id(p))
    return [e for e in els if e.node is None or id(e.node) not in ancestors]


def outermost(elements: Iterable[Element]) -> list[Element]:
    """Drop elements that sit inside another element of the set."""
    els = list(elements)
    ids = {id(e.node) for e in els if e.node is not None}
    return [e for e in els if e.node is None or not any(id(p) in ids for p in e.node.parents)]


def inside(e: Element, container: Element) -> bool:
    """True if element e is a descendant of container."""
    if e.node is None or container.node is None:
        return False
    return any(p is container.node for p in e.node.parents)


def children_of(page: Page, container: Element, category: Optional[str] = None) -> list[Element]:
    """Visible elements inside a container, optionally of one category."""
    return [e for e in page.elements if e.visible and inside(e, container)
            and (category is None or category in e.categories)]


def is_struck(e: Element) -> bool:
    """True for struck-through or 'was/MRP' prices."""
    if e.tag in ("s", "del", "strike"):
        return True
    rx = re.compile(r"\b(old|was|mrp|strike|original|list-?price|compare|crossed)\b", re.I)
    if rx.search(e.attrs.get("class", "")):
        return True
    if e.node is not None:
        for p in e.node.parents:
            if getattr(p, "name", None) in ("s", "del", "strike"):
                return True
    return False


def is_small_or_faint(e: Element) -> bool:
    """Below readable size or WCAG AA contrast."""
    return e.style.font_size_px < MIN_READABLE_PX or e.style.contrast < MIN_CONTRAST


def amounts_near(e: Element) -> list[float]:
    """Amounts in the element, else in its nearby context."""
    return e.amounts or parse_amounts(e.context)


# ------------------------------------------------------------------ names
def name_tokens(text: str) -> set[str]:
    """Significant lowercase word tokens with prices, quantities and numbers removed."""
    t = PRICE_RE.sub(" ", text)
    t = QTY_RE.sub(" ", t)
    words = re.findall(r"[a-z][a-z0-9+-]*", t.lower())
    return {w for w in words if len(w) >= 3 and w not in STOPWORDS}


def overlap(a: set[str], b: set[str]) -> float:
    """Share of tokens in `a` that also appear in `b`."""
    return len(a & b) / len(a) if a else 0.0


def quantity(text: str) -> int:
    """Quantity written in a line item, default 1."""
    m = QTY_RE.search(text)
    if not m:
        return 1
    n = next(g for g in m.groups() if g)
    return max(1, int(n))


# ------------------------------------------------------------------ pages
def label_text(e: Element, limit: int = 120) -> str:
    """The element's text plus its row's text when short. Real sites often put the label
    ('Platform Fee', 'Total Amount') and the amount ('₹23') in separate elements of one row."""
    bare_amount = not re.search(r"[A-Za-z]{3,}", PRICE_RE.sub(" ", e.text))  # e.g. just "₹23"
    if bare_amount and e.context and len(e.context) <= limit and e.text in e.context:
        return e.context
    return e.text


def page_total(page: Page) -> Optional[tuple[Element, float]]:
    """The page's order total: last visible 'total' price (subtotal only as fallback)."""
    totals, subtotals = [], []
    for e in page.by_category("price"):
        if not e.amounts or is_struck(e) or len(e.text) > 80:
            continue
        label = label_text(e, 80)
        if SUBTOTAL_RE.search(label):
            subtotals.append(e)
        elif TOTAL_RE.search(label) and not FEE_RE.search(label):
            totals.append(e)
    pick = (innermost(totals) or innermost(subtotals))
    if not pick:
        return None
    e = pick[-1]
    return e, e.amounts[-1]


def product_title(page: Page) -> str:
    """First visible h1 (else the page's first heading)."""
    for tag in ("h1", "h2"):
        for e in page.elements:
            if e.tag == tag and e.visible and e.text:
                return e.text
    return ""


def advertised_price(page: Page) -> Optional[tuple[Element, float]]:
    """Main price on a product page: first visible, non-struck price marked as a price."""
    prices = [e for e in page.by_category("price") if e.amounts and not is_struck(e)
              and e.tag not in ("input", "select", "label")]
    marked = [e for e in prices if re.search(r"price", e.attrs.get("class", "") + " " + e.attrs.get("id", ""), re.I)]
    pick = marked or [e for e in prices if len(e.text) <= 30]
    if not pick:
        return None
    return pick[0], pick[0].amounts[0]


def earlier_pages(page: Page, journey: Journey) -> list[Page]:
    """Pages before this one in the journey."""
    out = []
    for p in journey.pages:
        if p is page:
            break
        out.append(p)
    return out


def text_has(page: Page, rx: re.Pattern) -> bool:
    """Regex search over the page's visible text."""
    return bool(rx.search(page.visible_text))


def norm(text: str) -> str:
    """Lowercased, whitespace-normalized text."""
    return normalize_text(text).lower()
