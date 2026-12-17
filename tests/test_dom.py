"""DOM parsing: selectors, stable ids, visibility, labels, categories, amounts."""
from __future__ import annotations

import pytest

from scanner.dom import parse_amounts, parse_page
from scanner.models import Page
from tests.conftest import FIXTURES, find


def test_every_selector_selects_exactly_its_element(journey):
    for page in journey:
        assert page.elements, page.page_id
        for e in page.elements:
            hits = page.soup.select(e.selector)
            assert len(hits) == 1, (page.page_id, e.selector, len(hits))
            assert hits[0] is e.node


def test_element_ids_are_unique_and_stable_across_parses():
    html = (FIXTURES / "product.html").read_text(encoding="utf-8")
    a = parse_page(html, name="product.html", role="product")
    b = parse_page(html, name="product.html", role="product")
    ids_a = [e.element_id for e in a.elements]
    assert len(ids_a) == len(set(ids_a))
    assert ids_a == [e.element_id for e in b.elements]
    assert all(i.startswith("product:") for i in ids_a)


def test_ids_survive_unrelated_edit_elsewhere_when_anchored_on_id():
    html = (FIXTURES / "product.html").read_text(encoding="utf-8")
    edited = html.replace("<h1 id=\"title\">", "<div>New promo strip</div><h1 id=\"title\">")
    a = parse_page(html, name="product.html")
    b = parse_page(edited, name="product.html")
    accept_a = find(a, "Accept all", "button")
    accept_b = find(b, "Accept all", "button")
    assert accept_a.selector == accept_b.selector == "div#consent > button"
    assert accept_a.element_id == accept_b.element_id


def test_hidden_content_is_not_visible_text(product: Page):
    vt = product.visible_text
    for hidden in ("Secret upsell", "Hidden by attribute", "script text", "Enable JavaScript",
                   "a comment", "abc123"):
        assert hidden not in vt
    hidden_el = find(product, "Secret upsell")
    assert hidden_el.visible is False
    assert hidden_el.amounts == [999.0]  # detectors can still see a hidden fee
    assert find(product, "Hidden by attribute").visible is False
    assert not product.contains_text("Secret upsell ₹999")


def test_hidden_elements_kept_but_flagged():
    page = parse_page('<div style="display:none"><input type="checkbox" checked id="x">'
                      '<label for="x">Insurance ₹99</label></div>', name="t")
    box = [e for e in page.elements if e.tag == "input"]
    assert len(box) == 1
    assert box[0].visible is False
    assert box[0].attrs.get("checked") == "true"


def test_hidden_input_is_never_an_element(product: Page):
    assert not any(e.attrs.get("type") == "hidden" for e in product.elements)


def test_form_control_labels_and_state(product: Page):
    warranty = next(e for e in product.elements if e.attrs.get("id") == "warranty")
    assert warranty.text == "Extended warranty (+₹1,999)"
    assert warranty.attrs["checked"] == "true"
    assert "form_control" in warranty.categories and "price" in warranty.categories
    assert warranty.amounts == [1999.0]

    tos = next(e for e in product.elements if e.attrs.get("name") == "tos")
    assert tos.text == "I agree to the Terms of Sale"
    assert tos.attrs["required"] == "true"

    radio = next(e for e in product.elements if e.attrs.get("name") == "ship")
    assert radio.text == "Standard shipping"

    news = next(e for e in product.elements if e.attrs.get("name") == "news")
    assert news.text == "Send me deals"
    assert "checked" not in news.attrs

    qty = next(e for e in product.elements if e.tag == "select")
    assert qty.text == "Quantity 2"


@pytest.mark.parametrize("text,expected", [
    ("₹49,999", [49999.0]),
    ("₹1,23,456.50", [123456.5]),
    ("Rs. 499 only", [499.0]),
    ("Rs499", [499.0]),
    ("INR 1,000", [1000.0]),
    ("$19.99 and €5", [19.99, 5.0]),
    ("1,299 INR", [1299.0]),
    ("Hours 5 to 9", []),
    ("Order #12345", []),
    ("versions 2.5", []),
])
def test_parse_amounts(text, expected):
    assert parse_amounts(text) == expected


def test_categories(journey):
    product = journey.page("product")
    cart = journey.page("cart")
    checkout = journey.page("checkout")

    assert "timer" in find(product, "Offer ends in").categories
    assert "banner" in next(e for e in product.elements if e.attrs.get("id") == "consent").categories
    assert "button" in find(product, "Add to cart", "button").categories
    assert "button" in find(product, "Accept all").categories
    assert "link" in find(product, "Manage preferences").categories
    assert "price" in find(product, "₹49,999", "span").categories
    assert "text" in find(product, "Only 2 left").categories
    form = next(e for e in product.elements if e.tag == "form")  # has its own loose text node
    assert "button" not in form.categories

    rows = [e for e in cart.elements if e.tag == "tr" and "line_item" in e.categories]
    assert len(rows) == 2  # header row has no price
    assert "line_item" in next(e for e in cart.elements if "cart-item" in e.attrs.get("class", "")).categories
    assert "button" in find(cart, "Proceed to checkout").categories

    trial = find(checkout, "free trial")
    assert "terms" in trial.categories and "price" in trial.categories
    assert "cancellation" in find(checkout, "To cancel").categories


def test_context_is_nearby_block_text(journey):
    checkout = journey.page("checkout")
    fee = find(checkout, "Convenience fee")
    assert "Total: ₹52,446" in fee.context


def test_malformed_html_does_not_crash():
    page = parse_page("<div><p>Unclosed <b>bold <button>Buy ₹10</div></span>", name="bad")
    assert any("Buy ₹10" in e.text for e in page.elements)
    assert page.contains_text("Unclosed bold")


def test_contains_text_normalizes_whitespace(product: Page):
    assert product.contains_text("We use   cookies to\nimprove your experience.")
    assert not product.contains_text("We never use cookies")
    assert not product.contains_text("   ")
