"""CSS resolver: cascade order, font sizes, colours, contrast, visibility."""
from __future__ import annotations

import pytest

from scanner.dom import parse_page
from scanner.styles import contrast_ratio, specificity
from tests.conftest import find


def _el(html: str, text: str):
    return find(parse_page(html, name="t"), text)


def test_contrast_ratio_reference_values():
    assert contrast_ratio((0, 0, 0, 1), (1, 1, 1, 1)) == 21.0
    assert contrast_ratio((1, 1, 1, 1), (1, 1, 1, 1)) == 1.0
    grey = 0xCC / 255
    assert contrast_ratio((grey, grey, grey, 1), (1, 1, 1, 1)) == pytest.approx(1.61, abs=0.01)


def test_specificity_ordering():
    assert specificity("#a") > specificity(".a.b.c")
    assert specificity(".a") > specificity("div p span")
    assert specificity("a[href]") == (0, 0, 1, 1)
    assert specificity("ul li:first-child") == (0, 0, 1, 2)


def test_cascade_id_beats_class_beats_tag():
    html = "<style>p{color:#ff0000} .c{color:#00ff00} #i{color:#0000ff}</style><p id='i' class='c'>X</p>"
    assert _el(html, "X").style.color[:3] == (0.0, 0.0, 1.0)


def test_later_rule_wins_at_equal_specificity():
    html = "<style>.a{font-size:10px} .b{font-size:20px}</style><p class='a b'>X</p>"
    assert _el(html, "X").style.font_size_px == 20.0


def test_important_beats_inline():
    html = "<style>p{font-size:30px !important}</style><p style='font-size:8px'>X</p>"
    assert _el(html, "X").style.font_size_px == 30.0


def test_inline_beats_id():
    html = "<style>#i{font-size:30px}</style><p id='i' style='font-size:8px'>X</p>"
    assert _el(html, "X").style.font_size_px == 8.0


@pytest.mark.parametrize("decl,expected", [
    ("font-size:12px", 12.0), ("font-size:12pt", 16.0), ("font-size:0.5em", 10.0),
    ("font-size:2rem", 32.0), ("font-size:50%", 10.0), ("font-size:small", 13.0),
    ("font-size:smaller", 16.67), ("font-size:bogus", 20.0),
])
def test_font_size_units_relative_to_parent(decl, expected):
    html = f"<div style='font-size:20px'><span style='{decl}'>X</span></div>"
    assert _el(html, "X").style.font_size_px == pytest.approx(expected, abs=0.01)


def test_small_tag_and_headings_scale():
    assert _el("<p><small>X</small></p>", "X").style.font_size_px == pytest.approx(13.33, abs=0.01)
    assert _el("<h1>X</h1>", "X").style.font_size_px == 32.0


def test_background_inherited_and_contrast_uses_it(product):
    manage = find(product, "Manage preferences", "a")
    assert manage.style.font_size_px == 10.0
    assert manage.style.background[:3] == pytest.approx((0x22 / 255,) * 3)
    assert manage.style.contrast < 4.5
    accept = find(product, "Accept all", "button")
    assert accept.style.font_size_px == 18.0
    assert accept.style.contrast > 15


def test_fine_print_low_contrast_small(product):
    fp = find(product, "Prices include GST")
    assert fp.style.font_size_px == 12.0
    assert fp.style.contrast < 2.0


def test_uploaded_css_applies_and_print_media_ignored(journey):
    checkout = journey.page("checkout")
    sp = find(checkout, "To cancel")
    assert sp.style.font_size_px == 9.0
    assert sp.style.contrast < 2.0
    assert find(checkout, "Total: ₹52,446").visible is True


@pytest.mark.parametrize("html", [
    "<p style='display:none'>X</p>",
    "<p style='visibility:hidden'>X</p>",
    "<p style='opacity:0'>X</p>",
    "<p style='font-size:0'>X</p>",
    "<div style='display:none'><p>X</p></div>",
    "<div style='visibility:hidden'><p>X</p></div>",
    "<p hidden>X</p>",
])
def test_hidden_variants(html):
    page = parse_page(html, name="t")
    assert not page.contains_text("X")
    assert all(not e.visible for e in page.elements if "X" in e.text)


def test_visibility_can_be_restored_by_child():
    page = parse_page("<div style='visibility:hidden'><p style='visibility:visible'>X</p></div>", name="t")
    assert page.contains_text("X")


def test_opacity_multiplies_and_lowers_contrast():
    el = _el("<div style='opacity:.5'><p style='opacity:.5'>X</p></div>", "X")
    assert el.style.opacity == 0.25
    assert el.style.contrast < 3


def test_unsupported_and_broken_css_is_ignored():
    html = ("<style>a:hover{color:red} p::after{content:'x'} :::bad{color:red} "
            "p{color:} .ok{font-size:11px} @font-face{font-family:x}</style><p class='ok'>X</p>")
    el = _el(html, "X")
    assert el.style.font_size_px == 11.0
    assert el.style.color[:3] == (0.0, 0.0, 0.0)


def test_background_shorthand_with_image_and_color():
    el = _el("<div style=\"background: url(x.png) no-repeat #000\"><p style='color:#111'>X</p></div>", "X")
    assert el.style.background[:3] == (0.0, 0.0, 0.0)
    assert el.style.contrast < 1.5


SELECTORS = [
    "span", ".btn", "#consent", "div p span", ".promo span", ".promo > p > span", "section a",
    "div.card .price", "p + button", "p ~ a", "a[href]", "li:first-child", ".card:not(.promo) span",
    ".missing span", "#nope", "*", "div > *", "ul li a.more", "button.btn.big",
]


@pytest.mark.parametrize("selector", SELECTORS)
def test_indexed_matching_equals_full_select(selector):
    from bs4 import BeautifulSoup
    import soupsieve
    from scanner.styles import _TagIndex, _simple_hits

    html = ("<section><div class='card promo'><p>A <span class='price'>₹1</span></p><button class='btn big'>B</button>"
            "<a href='#' class='more'>m</a></div><div class='card'><p>C <span>₹2</span></p><a>x</a>"
            "<ul><li><a class='more' href='#'>1</a></li><li>2</li></ul></div><div id='consent'><p>c</p></div></section>")
    soup = BeautifulSoup(html, "lxml")
    pool = _TagIndex(soup).candidates(selector)
    hits = _simple_hits(selector, pool)
    if hits is None:
        hits = [t for t in pool if soupsieve.compile(selector).match(t)]
    assert {id(t) for t in hits} == {id(t) for t in soup.select(selector)}


def test_rule_cap_produces_warning(monkeypatch):
    from scanner import styles
    monkeypatch.setattr(styles, "MAX_RULES", 3)
    page = parse_page("<style>.a{} .b{color:red} .c{color:red} .d{color:red} .e{color:red}</style><p>X</p>", name="t")
    assert any("more than 3 rules" in w for w in page.warnings)


def test_match_budget_produces_warning(monkeypatch):
    from scanner import styles
    monkeypatch.setattr(styles, "MAX_MATCH_CHECKS", 1)
    page = parse_page("<style>p{color:red} span{color:blue} b{color:green}</style><p>X <span>Y</span><b>Z</b></p>",
                      name="t")
    assert any("approximate" in w for w in page.warnings)
