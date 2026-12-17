"""Turn a parsed Page into retrievable page chunks (KB2, built per scan).

One chunk per visible element with text. When a wrapper element has the
same text as a descendant (for example <div class="price"><span>₹499</span></div>),
the wrapper's categories are merged into the innermost chunk instead of
creating a duplicate.
"""
from __future__ import annotations

from typing import Iterable

from scanner.models import Chunk, Element, Journey, Page

CHUNK_VERSION = "page-v1"
MAX_CHUNK_TEXT = 600


def _meta(e: Element) -> dict:
    meta: dict = {"tag": e.tag, "page_order": e.order}
    if e.amounts:
        meta["amounts"] = list(e.amounts)
    if "form_control" in e.categories:
        meta["input_type"] = e.attrs.get("type", e.tag)
        for flag in ("checked", "required", "disabled"):
            if flag in e.attrs:
                meta[flag] = True
    meta["font_size_px"] = e.style.font_size_px
    meta["contrast"] = e.style.contrast
    return meta


def build_chunks(page: Page) -> list[Chunk]:
    """Build page chunks in document order. Deterministic for the same HTML."""
    chunks_by_eid: dict[str, Chunk] = {}
    # text -> chunk, registered on every ancestor of the element that produced it
    below: dict[int, dict[str, Chunk]] = {}

    for e in sorted(page.elements, key=lambda x: x.order, reverse=True):  # children first
        if not e.visible or not e.text:
            continue
        node = e.node
        existing = below.get(id(node), {}).get(e.text) if node is not None else None
        if existing is not None:
            for c in e.categories:
                if c != "text" and c not in existing.categories:
                    existing.categories.append(c)
            if "text" in existing.categories and len(existing.categories) > 1:
                existing.categories.remove("text")
            continue
        chunk = Chunk(
            id=f"page:{e.element_id}",
            kind="page",
            text=e.text[:MAX_CHUNK_TEXT],
            source=page.source,
            reference=f"{page.page_id} {e.selector}",
            version=CHUNK_VERSION,
            page_id=page.page_id,
            element_id=e.element_id,
            selector=e.selector,
            categories=list(e.categories),
            context=e.context,
            meta=_meta(e),
        )
        chunks_by_eid[e.element_id] = chunk
        if node is not None:
            for parent in node.parents:
                below.setdefault(id(parent), {}).setdefault(e.text, chunk)

    _merge_for_labels(page, chunks_by_eid)
    order = {e.element_id: e.order for e in page.elements}
    return sorted(chunks_by_eid.values(), key=lambda c: order[c.element_id or ""])


def _merge_for_labels(page: Page, chunks_by_eid: dict[str, Chunk]) -> None:
    """Drop <label for=x> chunks whose text equals control x's chunk (same words, one chunk)."""
    control_by_html_id = {
        e.attrs["id"]: chunks_by_eid[e.element_id]
        for e in page.elements
        if "form_control" in e.categories and "id" in e.attrs and e.element_id in chunks_by_eid
    }
    for e in page.elements:
        if e.tag != "label" or e.element_id not in chunks_by_eid:
            continue
        target = control_by_html_id.get(e.attrs.get("for", ""))
        if target is not None and target.text == chunks_by_eid[e.element_id].text:
            for c in chunks_by_eid.pop(e.element_id).categories:
                if c not in target.categories and c != "text":
                    target.categories.append(c)


def build_journey_chunks(journey: Journey | Iterable[Page]) -> list[Chunk]:
    """Chunks for every page, in journey order."""
    out: list[Chunk] = []
    for page in journey:
        out.extend(build_chunks(page))
    return out
