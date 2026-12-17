"""Data models shared by the scanner, chunker and detectors.

A scan produces a Journey: one or more Pages (product, cart, checkout ...),
each holding the parsed DOM and a flat list of Elements with stable ids,
CSS selectors, visible text and a resolved style.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterator, Optional

from bs4 import BeautifulSoup, Tag

PAGE_ROLES: tuple[str, ...] = ("product", "cart", "checkout", "page")
"""Known page roles, in journey order. 'page' is the fallback."""

RGBA = tuple[float, float, float, float]

_WS_RE = re.compile(r"\s+")


def normalize_text(text: str) -> str:
    """Collapse all whitespace (including non-breaking spaces) to single spaces."""
    return _WS_RE.sub(" ", text.replace("\xa0", " ")).strip()


@dataclass
class Style:
    """Resolved style for one element (only the properties FairClick needs)."""

    color: RGBA = (0.0, 0.0, 0.0, 1.0)
    background: RGBA = (1.0, 1.0, 1.0, 1.0)
    """Effective background behind the element (ancestors blended in)."""
    font_size_px: float = 16.0
    display: str = "inline"
    visibility: str = "visible"
    opacity: float = 1.0
    """Effective opacity (own opacity multiplied by every ancestor's)."""
    contrast: float = 21.0
    """WCAG contrast ratio between text colour and effective background."""
    visible: bool = True
    displayed: bool = True
    """False when this element or an ancestor has display:none / hidden.
    Unlike visibility, a child cannot undo this."""


@dataclass
class Element:
    """One DOM element worth tracking, with everything a detector needs."""

    element_id: str
    selector: str
    tag: str
    text: str
    """Visible text (normalized). For form controls this is the label text."""
    categories: list[str]
    attrs: dict[str, str]
    visible: bool
    context: str
    """Visible text of the nearest enclosing block, for 'nearby text'."""
    order: int
    """Position in document order (0-based)."""
    style: Style
    amounts: list[float] = field(default_factory=list)
    """Money amounts found in the text, in order."""
    text_from_attribute: bool = False
    """True when text came from aria-label/value/placeholder or a form label, not one text node run."""
    node: Optional[Tag] = field(default=None, repr=False, compare=False)

    def has(self, category: str) -> bool:
        """True if the element was classified with this category."""
        return category in self.categories


@dataclass
class Page:
    """A single parsed page of the scan."""

    page_id: str
    name: str
    role: str
    source: str
    html: str = field(repr=False)
    soup: BeautifulSoup = field(repr=False, compare=False)
    elements: list[Element] = field(default_factory=list, repr=False)
    visible_text: str = field(default="", repr=False)
    """All visible text of the page, normalized. Used to verify quotes."""
    attribute_texts: list[str] = field(default_factory=list, repr=False)
    """Accessible names of visible controls (aria-label, button value, control labels)."""
    warnings: list[str] = field(default_factory=list)
    snapshot_of: Optional[str] = None
    """For a re-scan: page_id of the earlier snapshot of the same page."""
    seconds_after: Optional[float] = None
    """For a re-scan: seconds elapsed since that earlier snapshot."""
    journey: Optional["Journey"] = field(default=None, repr=False, compare=False)

    def element(self, element_id: str) -> Optional[Element]:
        """Return the element with this id, or None."""
        return self._index().get(element_id)

    def by_category(self, category: str, visible_only: bool = True) -> list[Element]:
        """Elements tagged with a category, in document order."""
        return [
            e for e in self.elements
            if category in e.categories and (e.visible or not visible_only)
        ]

    def contains_text(self, quote: str) -> bool:
        """True if the quote appears verbatim (whitespace-normalized) in the page's
        visible text or in the accessible name of a visible control."""
        q = normalize_text(quote)
        if not q:
            return False
        return q in self.visible_text or any(q in t for t in self.attribute_texts)

    def _index(self) -> dict[str, Element]:
        cache = self.__dict__.get("_element_index")
        if cache is None or len(cache) != len(self.elements):
            cache = {e.element_id: e for e in self.elements}
            self.__dict__["_element_index"] = cache
        return cache


@dataclass
class Journey:
    """The ordered set of pages scanned together (product -> cart -> checkout)."""

    pages: list[Page]
    source: str = ""

    def __iter__(self) -> Iterator[Page]:
        return iter(self.pages)

    def __len__(self) -> int:
        return len(self.pages)

    def page(self, page_id: str) -> Optional[Page]:
        """Return the page with this id, or None."""
        for p in self.pages:
            if p.page_id == page_id:
                return p
        return None

    def by_role(self, role: str) -> list[Page]:
        """Pages with the given role, in journey order."""
        return [p for p in self.pages if p.role == role]


@dataclass
class Chunk:
    """A retrievable text unit. Schema shared with the knowledge base (Stage 3)."""

    id: str
    kind: str
    """guideline | playbook | example | page"""
    text: str
    source: str
    reference: str
    pattern: Optional[str] = None
    jurisdiction: Optional[str] = None
    version: str = "1"
    page_id: Optional[str] = None
    element_id: Optional[str] = None
    selector: Optional[str] = None
    categories: list[str] = field(default_factory=list)
    context: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Plain dict for JSON output and indexing."""
        return {
            "id": self.id,
            "kind": self.kind,
            "pattern": self.pattern,
            "text": self.text,
            "source": self.source,
            "reference": self.reference,
            "jurisdiction": self.jurisdiction,
            "version": self.version,
            "page_id": self.page_id,
            "element_id": self.element_id,
            "selector": self.selector,
            "categories": list(self.categories),
            "context": self.context,
            "meta": dict(self.meta),
        }
