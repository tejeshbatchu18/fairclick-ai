"""Parse HTML into a Page: stable element ids, CSS selectors, visible text,
resolved styles and a first classification of each element.

Classification here is descriptive only (price, button, timer ...). It
never decides whether something is a dark pattern; detectors do that.
"""
from __future__ import annotations

import hashlib
import re
from typing import Optional

from bs4 import BeautifulSoup, NavigableString, Tag
from bs4.element import Comment, Declaration, Doctype, ProcessingInstruction

from scanner.models import Element, Page, Style, normalize_text
from scanner.styles import HIDDEN_TAGS, compute_styles

# ---------------------------------------------------------------- patterns
_ALPHA_CUR = r"(?<![A-Za-z])(?:rs\.?|inr|usd|eur|gbp)"
_SYM_CUR = r"(?:₹|\$|€|£)"
_NUM = r"\d[\d,]*(?:\.\d{1,2})?"
PRICE_RE = re.compile(
    rf"(?:{_SYM_CUR}|{_ALPHA_CUR})\s?(?P<a>{_NUM})|(?P<b>{_NUM})\s?(?:{_SYM_CUR}|{_ALPHA_CUR}(?![A-Za-z]))",
    re.I,
)
TIMER_TEXT_RE = re.compile(
    r"\b\d{1,2}:\d{2}:\d{2}\b"
    r"|\b(?:offer|sale|deal|price|discount)?\s*(?:ends?|ending|expires?)\s+(?:in|soon|tonight|today)\b"
    r"|\bhurry\b"
    r"|\b\d+\s*(?:h|hrs?|hours?|m|mins?|minutes?|s|secs?|seconds?)\s+(?:left|remaining)\b",
    re.I,
)
TERMS_TEXT_RE = re.compile(
    r"\bterms\b|\bconditions\b|\bt&c|auto-?renew|\brenews?\b|\brecurring\b|\bbilled\b|"
    r"\bsubscription\b|\bfree trial\b|\btrial\b|\bmembership\b|per month|/\s?mo(?:nth)?\b|/\s?y(?:ea)?r\b|"
    r"\bannually\b|\bautomatically\b",
    re.I,
)
CANCEL_TEXT_RE = re.compile(r"\bcancel|\bcancellation|\brefund|\bunsubscribe|\bopt[- ]?out", re.I)

TIMER_ATTR_RE = re.compile(r"countdown|timer|clock|time-?left|deadline|expir", re.I)
BANNER_ATTR_RE = re.compile(r"cookie|consent|gdpr|banner|modal|popup|pop-up|overlay|toast|notice|promo", re.I)
LINE_ITEM_ATTR_RE = re.compile(
    r"cart[-_]?item|line[-_]?item|order[-_]?item|basket[-_]?item|bag[-_]?item|cart[-_]?row|item[-_]?row|order[-_]?line",
    re.I,
)
CART_SCOPE_RE = re.compile(r"cart|basket|bag|order|summary|checkout", re.I)
BUTTON_CLASS_RE = re.compile(r"(?:^|[-_\s])(btn|button)(?:$|[-_\s])", re.I)

INPUT_BUTTON_TYPES = {"submit", "button", "reset", "image"}
FORM_TAGS = {"input", "select", "textarea"}
BLOCK_TAGS = {
    "p", "li", "div", "section", "article", "form", "tr", "td", "th", "label", "fieldset",
    "header", "footer", "aside", "main", "nav", "dialog", "ul", "ol", "table", "dd", "dt",
}
BANNER_ROLES = {"dialog", "alertdialog", "banner", "alert"}
_ID_RE = re.compile(r"^[A-Za-z][\w-]*$")
_SKIP_STRING_TYPES = (Comment, Declaration, Doctype, ProcessingInstruction)
MAX_TEXT = 600
MAX_CONTEXT = 300


def parse_amounts(text: str) -> list[float]:
    """Return money amounts found in text (supports ₹, Rs., INR, $, €, £, Indian digit grouping)."""
    out = []
    for m in PRICE_RE.finditer(text):
        raw = (m.group("a") or m.group("b") or "").replace(",", "")
        try:
            out.append(float(raw))
        except ValueError:
            continue
    return out


def _attr_str(tag: Tag, name: str) -> str:
    v = tag.get(name)
    if isinstance(v, list):
        return " ".join(v)
    return str(v) if v is not None else ""


def _attrs(tag: Tag) -> dict[str, str]:
    """Flatten tag attributes to strings (boolean attributes become 'true')."""
    out = {}
    for k, v in tag.attrs.items():
        if isinstance(v, list):
            v = " ".join(v)
        out[k] = "true" if v == "" and k in ("checked", "selected", "required", "disabled", "hidden") else str(v)
    return out


class _SelectorBuilder:
    """Builds stable, unique CSS selectors (nth-of-type paths anchored on unique ids)."""

    def __init__(self, soup: BeautifulSoup) -> None:
        counts: dict[str, int] = {}
        for t in soup.find_all(id=True):
            i = _attr_str(t, "id")
            counts[i] = counts.get(i, 0) + 1
        self._unique_ids = {i for i, n in counts.items() if n == 1 and _ID_RE.match(i)}
        self._index: dict[int, int] = {}
        self._multi: dict[int, bool] = {}

    def _nth(self, tag: Tag) -> tuple[int, bool]:
        if id(tag) not in self._index:
            parent = tag.parent
            seen: dict[str, list[Tag]] = {}
            for c in parent.children if parent is not None else [tag]:
                if isinstance(c, Tag):
                    seen.setdefault(c.name, []).append(c)
            for group in seen.values():
                for n, c in enumerate(group, start=1):
                    self._index[id(c)] = n
                    self._multi[id(c)] = len(group) > 1
        return self._index[id(tag)], self._multi[id(tag)]

    def build(self, tag: Tag) -> str:
        parts: list[str] = []
        node: Optional[Tag] = tag
        while isinstance(node, Tag) and node.name != "[document]":
            node_id = _attr_str(node, "id")
            if node_id in self._unique_ids:
                parts.append(f"{node.name}#{node_id}")
                break
            if node.name in ("html", "body", "head"):
                parts.append(node.name)
            else:
                n, multi = self._nth(node)
                parts.append(f"{node.name}:nth-of-type({n})" if multi else node.name)
            node = node.parent
        return " > ".join(reversed(parts))


def visible_text_of(tag: Tag, styles: dict[int, Style], include_hidden: bool = False) -> str:
    """Text of the tag's visible descendants (hidden nodes and scripts excluded).

    With include_hidden=True, CSS-hidden text is kept (scripts/styles still dropped);
    used only to describe hidden elements to detectors, never for chunks or quotes.
    """
    pieces = []
    for s in tag.descendants:
        if not isinstance(s, NavigableString) or isinstance(s, _SKIP_STRING_TYPES):
            continue
        parent = s.parent
        if parent is None or parent.name in HIDDEN_TAGS:
            continue
        st = styles.get(id(parent))
        if not include_hidden and st is not None and not st.visible:
            continue
        pieces.append(str(s))
    return normalize_text(" ".join(pieces))


def _own_text(tag: Tag) -> str:
    return normalize_text(" ".join(
        str(c) for c in tag.children
        if isinstance(c, NavigableString) and not isinstance(c, _SKIP_STRING_TYPES)
    ))


def _control_label(tag: Tag, soup: BeautifulSoup, styles: dict[int, Style]) -> str:
    """Best visible label for a form control."""
    tid = _attr_str(tag, "id")
    if tid:
        lab = soup.find("label", attrs={"for": tid})
        if isinstance(lab, Tag):
            t = visible_text_of(lab, styles)
            if t:
                return t
    wrap = tag.find_parent("label")
    if isinstance(wrap, Tag):
        t = visible_text_of(wrap, styles)
        if t:
            return t
    for attr in ("aria-label", "title", "placeholder"):
        v = normalize_text(_attr_str(tag, attr))
        if v:
            return v
    labelled = _attr_str(tag, "aria-labelledby")
    if labelled:
        texts = []
        for ref in labelled.split():
            ref_tag = soup.find(id=ref)
            if isinstance(ref_tag, Tag):
                texts.append(visible_text_of(ref_tag, styles))
        if any(texts):
            return normalize_text(" ".join(texts))
    sib_text = []
    for sib in tag.next_siblings:
        if isinstance(sib, Tag) and sib.name in FORM_TAGS | {"br", "button"}:
            break
        if isinstance(sib, NavigableString) and not isinstance(sib, _SKIP_STRING_TYPES):
            sib_text.append(str(sib))
        elif isinstance(sib, Tag):
            sib_text.append(visible_text_of(sib, styles))
        if len(" ".join(sib_text)) > 160:
            break
    return normalize_text(" ".join(sib_text))[:160]


def _element_text(tag: Tag, soup: BeautifulSoup, styles: dict[int, Style]) -> tuple[str, bool]:
    """Visible text for an element, and whether it came from attributes/labels.

    Form controls and icon-only buttons fall back to their accessible name.
    """
    if tag.name in FORM_TAGS:
        input_type = _attr_str(tag, "type").lower()
        if tag.name == "input" and input_type in INPUT_BUTTON_TYPES:
            return normalize_text(_attr_str(tag, "value") or _attr_str(tag, "aria-label") or _attr_str(tag, "alt")), True
        label = _control_label(tag, soup, styles)
        if tag.name == "select":
            opt = tag.find("option", selected=True) or tag.find("option")
            chosen = normalize_text(opt.get_text(" ")) if isinstance(opt, Tag) else ""
            return normalize_text(f"{label} {chosen}"), True
        return label, True
    text = visible_text_of(tag, styles)
    if text:
        return text, False
    st = styles.get(id(tag))
    if st is not None and not st.visible:
        hidden_text = visible_text_of(tag, styles, include_hidden=True)
        if hidden_text:
            return hidden_text, False
    text = normalize_text(_attr_str(tag, "aria-label") or _attr_str(tag, "title"))
    if not text:
        img = tag.find("img", alt=True)
        if isinstance(img, Tag):
            text = normalize_text(_attr_str(img, "alt"))
    return text, bool(text)


def _attr_blob(tag: Tag) -> str:
    """id + class + data-* attribute names and values, for regex matching."""
    bits = [_attr_str(tag, "id"), _attr_str(tag, "class")]
    for k, v in tag.attrs.items():
        if k.startswith("data-"):
            bits.append(k)
            bits.append(v if isinstance(v, str) else " ".join(v))
    return " ".join(bits)


def classify(tag: Tag, text: str) -> list[str]:
    """Descriptive categories for an element. Order is stable."""
    cats: list[str] = []
    name = tag.name
    role = _attr_str(tag, "role").lower()
    input_type = _attr_str(tag, "type").lower()
    blob = _attr_blob(tag)

    if name == "button" or (name == "input" and input_type in INPUT_BUTTON_TYPES) or role == "button" \
            or (name in ("a", "span", "div") and BUTTON_CLASS_RE.search(_attr_str(tag, "class"))):
        cats.append("button")
    elif name == "a" and tag.has_attr("href"):
        cats.append("link")
    if name in FORM_TAGS and "button" not in cats:
        cats.append("form_control")
    if text and PRICE_RE.search(text) and len(text) <= 200:
        cats.append("price")
    if LINE_ITEM_ATTR_RE.search(blob) or (
        name == "tr" and PRICE_RE.search(text or "")
        and any(CART_SCOPE_RE.search(_attr_blob(p)) for p in tag.parents if isinstance(p, Tag))
    ):
        cats.append("line_item")
    if role in BANNER_ROLES or name == "dialog" or BANNER_ATTR_RE.search(blob):
        cats.append("banner")
    if TIMER_ATTR_RE.search(blob) or (text and TIMER_TEXT_RE.search(text)):
        cats.append("timer")
    if text and TERMS_TEXT_RE.search(text):
        cats.append("terms")
    if text and CANCEL_TEXT_RE.search(text):
        cats.append("cancellation")
    if not cats and text:
        cats.append("text")
    return cats


def _is_candidate(tag: Tag) -> bool:
    """Should this tag become a tracked Element?"""
    if tag.name in HIDDEN_TAGS or tag.name in ("html", "body", "br", "hr", "svg", "path", "option"):
        return False
    if tag.name == "input" and _attr_str(tag, "type").lower() == "hidden":
        return False
    if tag.name in FORM_TAGS or tag.name in ("button", "a", "dialog"):
        return True
    if _attr_str(tag, "role").lower() in BANNER_ROLES | {"button"}:
        return True
    blob = _attr_blob(tag)
    if blob.strip() and (TIMER_ATTR_RE.search(blob) or BANNER_ATTR_RE.search(blob) or LINE_ITEM_ATTR_RE.search(blob)):
        return True
    if tag.name == "tr":
        return True
    return bool(_own_text(tag))


def _context(tag: Tag, own: str, styles: dict[int, Style], cache: dict[int, str]) -> str:
    """Visible text of the nearest enclosing block that adds something beyond the element."""
    for parent in tag.parents:
        if not isinstance(parent, Tag) or parent.name in ("[document]", "html", "body"):
            break
        if parent.name not in BLOCK_TAGS:
            continue
        if id(parent) not in cache:
            cache[id(parent)] = visible_text_of(parent, styles)
        t = cache[id(parent)]
        if t and t != own:
            return t[:MAX_CONTEXT]
    return ""


def page_slug(name: str) -> str:
    """Filesystem- and id-safe slug for a page name."""
    base = re.sub(r"\.(html?|htm)$", "", name.strip().lower())
    slug = re.sub(r"[^a-z0-9]+", "-", base).strip("-")
    return slug or "page"


def parse_page(html: str, name: str = "pasted", role: str = "page", source: str = "pasted",
               extra_css: str = "", page_id: Optional[str] = None) -> Page:
    """Parse HTML into a Page with elements, styles and visible text."""
    try:
        soup = BeautifulSoup(html, "lxml")
    except Exception:  # noqa: BLE001 - fall back if lxml is unavailable
        soup = BeautifulSoup(html, "html.parser")

    css_parts = [s.get_text() for s in soup.find_all("style") if not s.find_parent("noscript")]
    style_warnings: list[str] = []
    styles = compute_styles(soup, "\n".join(css_parts + [extra_css]), style_warnings)
    pid = page_id or page_slug(name)
    selectors = _SelectorBuilder(soup)

    body = soup.body or soup
    elements: list[Element] = []
    used_ids: set[str] = set()
    context_cache: dict[int, str] = {}
    attribute_texts: list[str] = []
    for order, tag in enumerate(t for t in body.find_all(True)):
        if not _is_candidate(tag) or any(p.name in HIDDEN_TAGS for p in tag.parents if isinstance(p, Tag)):
            continue
        text, from_attr = _element_text(tag, soup, styles)
        text = text[:MAX_TEXT]
        cats = classify(tag, text)
        if not cats:
            continue
        selector = selectors.build(tag)
        eid = f"{pid}:{hashlib.sha1(selector.encode()).hexdigest()[:8]}"
        while eid in used_ids:  # practically never, but keep ids unique
            eid += "x"
        used_ids.add(eid)
        style = styles.get(id(tag), Style())
        elements.append(Element(
            element_id=eid,
            selector=selector,
            tag=tag.name,
            text=text,
            categories=cats,
            attrs=_attrs(tag),
            visible=style.visible,
            context=_context(tag, text, styles, context_cache),
            order=order,
            style=style,
            amounts=parse_amounts(text) if "price" in cats else [],
            text_from_attribute=from_attr,
            node=tag,
        ))
        if from_attr and text and style.visible:
            attribute_texts.append(text)

    return Page(
        page_id=pid,
        name=name,
        role=role,
        source=source,
        html=html,
        soup=soup,
        elements=elements,
        visible_text=visible_text_of(body, styles),
        attribute_texts=attribute_texts,
        warnings=style_warnings,
    )
