"""Page chunks: schema, determinism, de-duplication, hidden text excluded."""
from __future__ import annotations

from scanner.chunker import build_chunks, build_journey_chunks
from scanner.dom import parse_page
from tests.conftest import FIXTURES

SCHEMA_KEYS = {"id", "kind", "pattern", "text", "source", "reference", "jurisdiction", "version"}


def test_chunk_schema(journey):
    chunks = build_journey_chunks(journey)
    assert chunks
    for c in chunks:
        d = c.to_dict()
        assert SCHEMA_KEYS <= set(d)
        assert d["kind"] == "page"
        assert d["pattern"] is None
        assert d["text"]
        assert d["reference"].startswith(c.page_id + " ")
        assert d["source"].startswith("file:")


def test_every_chunk_text_is_verbatim_page_text(journey):
    for page in journey:
        for c in build_chunks(page):
            assert page.contains_text(c.text), c.text


def test_chunks_are_deterministic():
    html = (FIXTURES / "product.html").read_text(encoding="utf-8")
    a = [c.to_dict() for c in build_chunks(parse_page(html, name="product.html"))]
    b = [c.to_dict() for c in build_chunks(parse_page(html, name="product.html"))]
    assert a == b
    assert len({c["id"] for c in a}) == len(a)


def test_wrapper_with_same_text_merges_into_inner_chunk():
    page = parse_page("<div class='cart-item'><span>Gift wrap ₹49</span></div>", name="cart")
    chunks = build_chunks(page)
    texts = [c.text for c in chunks]
    assert texts.count("Gift wrap ₹49") == 1
    only = chunks[0]
    assert only.selector.endswith("span")
    assert "line_item" in only.categories and "price" in only.categories


def test_hidden_elements_produce_no_chunks(product):
    texts = " ".join(c.text for c in build_chunks(product))
    assert "Secret upsell" not in texts
    assert "Hidden by attribute" not in texts


def test_label_for_control_merged_into_control_chunk(product):
    chunks = build_chunks(product)
    warranty = [c for c in chunks if c.text == "Extended warranty (+₹1,999)"]
    assert len(warranty) == 1
    assert warranty[0].meta["tag"] == "input"


def test_attribute_text_is_verifiable_but_flagged(product):
    radio = next(e for e in product.elements if e.attrs.get("name") == "ship")
    assert radio.text_from_attribute is True
    assert "Standard shipping" not in product.visible_text
    assert product.contains_text("Standard shipping")


def test_form_control_meta(product):
    chunks = build_chunks(product)
    warranty = next(c for c in chunks if c.text == "Extended warranty (+₹1,999)")
    assert warranty.meta["checked"] is True
    assert warranty.meta["amounts"] == [1999.0]
    assert warranty.meta["input_type"] == "checkbox"


def test_journey_chunks_in_journey_order(journey):
    pages = [c.page_id for c in build_journey_chunks(journey)]
    first_seen = list(dict.fromkeys(pages))
    assert first_seen == ["product", "cart", "checkout"]
