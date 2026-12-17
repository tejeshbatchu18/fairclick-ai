"""Ingest: pasted HTML, uploaded files, and URL fetching (no real network)."""
from __future__ import annotations

import socket

import pytest
import requests

from scanner import ingest
from scanner.ingest import IngestError, guess_role, ingest_files, ingest_pasted, ingest_url
from tests.conftest import FIXTURES

PUBLIC_IP = "93.184.216.34"


def public_resolver(host, port, *a, **k):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, port))]


class FakeResponse:
    def __init__(self, status=200, body=b"", headers=None):
        self.status_code = status
        self._body = body
        self.headers = headers if headers is not None else {"Content-Type": "text/html; charset=utf-8"}
        self.closed = False

    def iter_content(self, chunk_size=65536):
        for i in range(0, len(self._body), chunk_size):
            yield self._body[i:i + chunk_size]

    def close(self):
        self.closed = True


class FakeSession:
    """Maps URL -> FakeResponse and records calls."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        r = self.routes.get(url)
        if isinstance(r, Exception):
            raise r
        return r if r is not None else FakeResponse(404, b"not found")


PAGE = b"<html><head><link rel='stylesheet' href='/s.css'></head><body><p class='x'>Total \xe2\x82\xb9100</p></body></html>"


# --------------------------------------------------------------- roles + pasted
@pytest.mark.parametrize("name,role", [
    ("checkout.html", "checkout"), ("my-cart.htm", "cart"), ("basket", "cart"),
    ("product_page.html", "product"), ("/payment/step2", "checkout"), ("home.html", "page"),
])
def test_guess_role(name, role):
    assert guess_role(name) == role


def test_ingest_pasted():
    j = ingest_pasted("<p>Hello ₹5</p>", name="pasted")
    assert len(j) == 1
    assert j.pages[0].role == "page"
    assert j.pages[0].journey is j
    assert j.pages[0].source == "pasted:pasted"


@pytest.mark.parametrize("bad", ["", "   \n  "])
def test_empty_paste_rejected(bad):
    with pytest.raises(IngestError):
        ingest_pasted(bad)


def test_unknown_role_rejected():
    with pytest.raises(IngestError):
        ingest_pasted("<p>x</p>", role="landing")


# --------------------------------------------------------------- files
def test_files_ordered_by_role_and_css_shared(journey):
    assert [p.page_id for p in journey] == ["product", "cart", "checkout"]
    assert [p.role for p in journey] == ["product", "cart", "checkout"]
    assert journey.pages[2].source == "file:checkout.html"


def test_files_as_bytes_with_explicit_roles():
    j = ingest_files([("a.html", b"<p>one</p>"), ("b.html", b"<p>two</p>")],
                     roles={"a.html": "checkout", "b.html": "product"})
    assert [p.page_id for p in j] == ["b", "a"]


def test_duplicate_names_get_unique_ids_and_element_ids():
    j = ingest_files([("cart.html", b"<p>one</p>"), ("Cart.HTML", b"<p>two</p>")])
    ids = [p.page_id for p in j]
    assert ids == ["cart", "cart-2"]
    second = j.pages[1]
    assert all(e.element_id.startswith("cart-2:") for e in second.elements)
    assert second.element(second.elements[0].element_id) is second.elements[0]


def test_non_html_files_rejected():
    with pytest.raises(IngestError, match="evil.exe"):
        ingest_files([("p.html", b"<p>x</p>"), ("evil.exe", b"MZ")])


def test_css_only_upload_rejected():
    with pytest.raises(IngestError):
        ingest_files([("s.css", b"p{}")])


def test_too_many_pages_rejected():
    files = [(f"p{i}.html", b"<p>x</p>") for i in range(ingest.MAX_PAGES + 1)]
    with pytest.raises(IngestError):
        ingest_files(files)


def test_oversized_file_rejected(monkeypatch):
    monkeypatch.setattr(ingest, "MAX_PAGE_BYTES", 10)
    with pytest.raises(IngestError):
        ingest_files([("p.html", b"<p>" + b"x" * 20 + b"</p>")])


def test_non_utf8_bytes_decoded():
    j = ingest_files([("p.html", "<meta charset='windows-1252'><p>Caf\xe9 €5</p>".encode("windows-1252"))])
    assert j.pages[0].contains_text("Café €5")


# --------------------------------------------------------------- URL
def test_url_fetch_with_timeout_user_agent_and_linked_css():
    sess = FakeSession({
        "https://shop.example/robots.txt": FakeResponse(200, b"User-agent: *\nAllow: /\n", {"Content-Type": "text/plain"}),
        "https://shop.example/cart": FakeResponse(200, PAGE),
        "https://shop.example/s.css": FakeResponse(200, b".x{font-size:9px}", {"Content-Type": "text/css"}),
    })
    j = ingest_url("shop.example/cart", session=sess, resolver=public_resolver)
    page = j.pages[0]
    assert page.role == "cart" and page.page_id == "cart"
    assert page.source == "https://shop.example/cart"
    assert page.contains_text("Total ₹100")
    assert page.elements[0].style.font_size_px == 9.0
    for _, kw in sess.calls:
        assert kw["timeout"] == ingest.TIMEOUT_S
        assert kw["headers"]["User-Agent"] == ingest.USER_AGENT
        assert kw["allow_redirects"] is False


def test_robots_disallow_blocks_fetch():
    sess = FakeSession({
        "https://shop.example/robots.txt": FakeResponse(200, b"User-agent: *\nDisallow: /\n"),
        "https://shop.example/cart": FakeResponse(200, PAGE),
    })
    with pytest.raises(IngestError, match="robots"):
        ingest_url("https://shop.example/cart", session=sess, resolver=public_resolver)
    assert all("cart" not in u for u, _ in sess.calls)


def test_missing_robots_allows_fetch():
    sess = FakeSession({"https://shop.example/cart": FakeResponse(200, PAGE)})
    j = ingest_url("https://shop.example/cart", session=sess, resolver=public_resolver, fetch_css=False)
    assert j.pages[0].contains_text("Total ₹100")


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "192.168.1.1", "169.254.169.254", "::1"])
def test_private_addresses_refused(ip):
    def resolver(host, port, *a, **k):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]
    sess = FakeSession({})
    with pytest.raises(IngestError, match="private or local"):
        ingest_url("http://internal.example/", session=sess, resolver=resolver, respect_robots=False)
    assert sess.calls == []


def test_redirect_to_private_address_refused():
    def resolver(host, port, *a, **k):
        ip = "127.0.0.1" if host == "localhost" else PUBLIC_IP
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]
    sess = FakeSession({"https://shop.example/go": FakeResponse(302, b"", {"Location": "http://localhost/admin"})})
    with pytest.raises(IngestError, match="private or local"):
        ingest_url("https://shop.example/go", session=sess, resolver=resolver, respect_robots=False)


def test_public_redirect_followed():
    sess = FakeSession({
        "https://shop.example/old": FakeResponse(301, b"", {"Location": "/checkout"}),
        "https://shop.example/checkout": FakeResponse(200, PAGE),
    })
    j = ingest_url("https://shop.example/old", session=sess, resolver=public_resolver,
                   respect_robots=False, fetch_css=False)
    assert j.pages[0].source == "https://shop.example/checkout"
    assert j.pages[0].role == "checkout"


def test_redirect_loop_stops():
    sess = FakeSession({"https://shop.example/a": FakeResponse(302, b"", {"Location": "/a"})})
    with pytest.raises(IngestError, match="redirects"):
        ingest_url("https://shop.example/a", session=sess, resolver=public_resolver, respect_robots=False)


@pytest.mark.parametrize("url", ["ftp://shop.example/x", "file:///etc/passwd", "javascript:alert(1)"])
def test_bad_scheme_refused(url):
    with pytest.raises(IngestError):
        ingest_url(url, session=FakeSession({}), resolver=public_resolver, respect_robots=False)


def test_unresolvable_host():
    def resolver(*a, **k):
        raise socket.gaierror("nope")
    with pytest.raises(IngestError, match="resolve"):
        ingest_url("https://nope.invalid/", session=FakeSession({}), resolver=resolver, respect_robots=False)


def test_non_html_content_type_refused():
    sess = FakeSession({"https://shop.example/f.pdf": FakeResponse(200, b"%PDF", {"Content-Type": "application/pdf"})})
    with pytest.raises(IngestError, match="not an HTML page"):
        ingest_url("https://shop.example/f.pdf", session=sess, resolver=public_resolver, respect_robots=False)


def test_http_error_and_network_error():
    sess = FakeSession({"https://shop.example/x": FakeResponse(500, b"oops")})
    with pytest.raises(IngestError, match="HTTP 500"):
        ingest_url("https://shop.example/x", session=sess, resolver=public_resolver, respect_robots=False)
    sess = FakeSession({"https://shop.example/x": requests.Timeout("slow")})
    with pytest.raises(IngestError, match="Timeout"):
        ingest_url("https://shop.example/x", session=sess, resolver=public_resolver, respect_robots=False)


def test_oversized_download_stops(monkeypatch):
    monkeypatch.setattr(ingest, "MAX_PAGE_BYTES", 50)
    sess = FakeSession({"https://shop.example/x": FakeResponse(200, b"<p>" + b"x" * 200 + b"</p>")})
    with pytest.raises(IngestError, match="larger"):
        ingest_url("https://shop.example/x", session=sess, resolver=public_resolver, respect_robots=False)


def test_failed_stylesheet_becomes_warning():
    sess = FakeSession({"https://shop.example/cart": FakeResponse(200, PAGE)})
    j = ingest_url("https://shop.example/cart", session=sess, resolver=public_resolver, respect_robots=False)
    assert any("HTTP 404" in w for w in j.pages[0].warnings)


def test_fixture_file_paths_accepted():
    j = ingest_files([FIXTURES / "cart.html"])
    assert j.pages[0].role == "cart"
