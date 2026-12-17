"""Ingest pages from a URL, pasted HTML, or uploaded files into a Journey.

URL fetching is deliberately polite and defensive: fixed timeout, honest
user agent, robots.txt respected, size cap, and a guard that refuses
private, loopback and link-local addresses (including after redirects),
because the API will fetch URLs on a server.
"""
from __future__ import annotations

import ipaddress
import logging
import re
import socket
import time
from pathlib import Path
from typing import Callable, Iterable, Optional, Union
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup, UnicodeDammit

from scanner.dom import parse_page
from scanner.models import PAGE_ROLES, Journey, Page

log = logging.getLogger(__name__)

USER_AGENT = "FairClickAI/0.1 (dark-pattern checker; polite single-page fetch)"
TIMEOUT_S = 10
MAX_PAGE_BYTES = 5_000_000
MAX_CSS_BYTES = 1_000_000
MAX_CSS_FILES = 5
MAX_PAGES = 10
MAX_REDIRECTS = 5
PAGE_EXTS = {".html", ".htm"}
CSS_EXTS = {".css"}

Resolver = Callable[..., list]
FileInput = Union[str, Path, tuple[str, bytes]]

_ROLE_HINTS = (
    ("checkout", re.compile(r"checkout|payment|pay|order|confirm", re.I)),
    ("cart", re.compile(r"cart|basket|bag", re.I)),
    ("product", re.compile(r"product|item|pdp|detail|plan|pricing", re.I)),
)


class IngestError(ValueError):
    """Raised when input cannot be ingested. The message is safe to show users."""


# ------------------------------------------------------------------ helpers
def guess_role(name: str) -> str:
    """Guess a page role from a file name or URL path."""
    for role, rx in _ROLE_HINTS:
        if rx.search(name):
            return role
    return "page"


def decode_bytes(data: bytes) -> str:
    """Decode HTML/CSS bytes using declared or detected encoding."""
    return UnicodeDammit(data, ["utf-8", "windows-1252"]).unicode_markup or ""


def build_journey(pages: list[Page], source: str = "") -> Journey:
    """Order pages product -> cart -> checkout -> other, make ids unique, link them."""
    rank = {r: i for i, r in enumerate(PAGE_ROLES)}
    ordered = sorted(enumerate(pages), key=lambda ip: (rank.get(ip[1].role, len(rank)), ip[0]))
    seen: dict[str, int] = {}
    result: list[Page] = []
    for _, page in ordered:
        n = seen.get(page.page_id, 0) + 1
        seen[page.page_id] = n
        if n > 1:
            _rename(page, f"{page.page_id}-{n}")
        result.append(page)
    journey = Journey(pages=result, source=source)
    for p in result:
        p.journey = journey
    return journey


def _rename(page: Page, new_id: str) -> None:
    """Change a page id and the element ids derived from it."""
    old = page.page_id
    page.page_id = new_id
    for e in page.elements:
        e.element_id = new_id + e.element_id[len(old):]
    page.__dict__.pop("_element_index", None)


# ------------------------------------------------------------------ pasted HTML
def ingest_html(html: str, name: str = "pasted", role: Optional[str] = None,
                extra_css: str = "") -> Page:
    """Parse one pasted HTML string into a Page."""
    if not html or not html.strip():
        raise IngestError("The pasted HTML is empty.")
    if len(html.encode("utf-8", "ignore")) > MAX_PAGE_BYTES:
        raise IngestError(f"The pasted HTML is larger than {MAX_PAGE_BYTES // 1_000_000} MB.")
    r = role or guess_role(name)
    if r not in PAGE_ROLES:
        raise IngestError(f"Unknown page role '{r}'. Use one of: {', '.join(PAGE_ROLES)}.")
    return parse_page(html, name=name, role=r, source=f"pasted:{name}", extra_css=extra_css)


def ingest_pasted(html: str, name: str = "pasted", role: Optional[str] = None) -> Journey:
    """Pasted HTML as a one-page Journey."""
    return build_journey([ingest_html(html, name=name, role=role)], source="pasted")


# ------------------------------------------------------------------ files
def _read_file(item: FileInput) -> tuple[str, bytes]:
    if isinstance(item, tuple):
        return item[0], item[1]
    p = Path(item)
    if p.stat().st_size > MAX_PAGE_BYTES:
        raise IngestError(f"'{p.name}' is larger than {MAX_PAGE_BYTES // 1_000_000} MB.")
    return p.name, p.read_bytes()


def ingest_files(files: Iterable[FileInput], roles: Optional[dict[str, str]] = None) -> Journey:
    """Ingest uploaded .html/.htm pages plus optional .css files shared by all pages.

    `files` items are paths or (filename, bytes) pairs. `roles` maps a
    filename to an explicit role; otherwise the role is guessed from the name.
    """
    roles = roles or {}
    html_files: list[tuple[str, bytes]] = []
    css_parts: list[str] = []
    rejected: list[str] = []
    for item in files:
        name, data = _read_file(item)
        ext = Path(name).suffix.lower()
        if len(data) > MAX_PAGE_BYTES:
            raise IngestError(f"'{name}' is larger than {MAX_PAGE_BYTES // 1_000_000} MB.")
        if ext in PAGE_EXTS:
            html_files.append((name, data))
        elif ext in CSS_EXTS:
            css_parts.append(decode_bytes(data))
        else:
            rejected.append(name)
    if rejected:
        raise IngestError("Only .html, .htm and .css files are accepted. Rejected: " + ", ".join(rejected))
    if not html_files:
        raise IngestError("No .html files were uploaded.")
    if len(html_files) > MAX_PAGES:
        raise IngestError(f"Upload at most {MAX_PAGES} pages per scan.")

    extra_css = "\n".join(css_parts)
    pages = [
        ingest_html(decode_bytes(data), name=name, role=roles.get(name), extra_css=extra_css)
        for name, data in html_files
    ]
    for p, (name, _) in zip(pages, html_files):
        p.source = f"file:{name}"
    return build_journey(pages, source="files")


# ------------------------------------------------------------------ re-scan
def ingest_rescan(first_html: str, second_html: str, seconds_between: float,
                  name: str = "page", role: Optional[str] = None) -> Journey:
    """Two snapshots of the same page taken `seconds_between` apart.

    Used to check whether a countdown actually runs down (P2 countdown_reset).
    """
    if seconds_between <= 0:
        raise IngestError("The time between the two snapshots must be positive.")
    first = ingest_html(first_html, name=name, role=role)
    second = ingest_html(second_html, name=name, role=first.role)
    journey = build_journey([first, second], source="rescan")
    second.snapshot_of = first.page_id
    second.seconds_after = float(seconds_between)
    return journey


def rescan_url(url: str, wait_seconds: float = 30, session: Optional[requests.Session] = None,
               resolver: Resolver = socket.getaddrinfo, sleep: Callable[[float], None] = time.sleep,
               clock: Callable[[], float] = time.monotonic, **kwargs) -> Journey:
    """Fetch a URL twice, `wait_seconds` apart, and return both snapshots."""
    sess = session or requests.Session()
    robots = kwargs.pop("respect_robots", True)
    t0 = clock()
    first = ingest_url(url, session=sess, resolver=resolver, respect_robots=robots, **kwargs).pages[0]
    sleep(wait_seconds)
    second = ingest_url(url, session=sess, resolver=resolver, respect_robots=False, **kwargs).pages[0]
    elapsed = max(clock() - t0, 0.001)
    journey = build_journey([first, second], source=f"rescan:{url}")
    second.snapshot_of = first.page_id
    second.seconds_after = elapsed
    return journey


# ------------------------------------------------------------------ URL
def check_public_host(url: str, resolver: Resolver = socket.getaddrinfo) -> None:
    """Refuse non-http(s) URLs and hosts that resolve to non-public addresses."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise IngestError("Only http:// and https:// URLs can be scanned.")
    host = parsed.hostname
    if not host:
        raise IngestError("The URL has no host name.")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise IngestError("The URL has an invalid port.") from exc
    try:
        infos = resolver(host, port)
    except (socket.gaierror, OSError) as exc:
        raise IngestError(f"Could not resolve host '{host}'.") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global or ip.is_multicast:
            raise IngestError("That address is private or local, so FairClick will not fetch it.")


def _read_limited(resp: requests.Response, limit: int) -> bytes:
    buf = bytearray()
    for chunk in resp.iter_content(chunk_size=65536):
        buf.extend(chunk)
        if len(buf) > limit:
            raise IngestError(f"The page is larger than {limit // 1_000_000} MB.")
    return bytes(buf)


def _get(session: requests.Session, url: str, timeout: float, resolver: Resolver,
         limit: int) -> tuple[str, requests.Response, bytes]:
    """GET with manual redirects so every hop passes the public-host check."""
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        check_public_host(current, resolver)
        try:
            resp = session.get(current, timeout=timeout, headers={"User-Agent": USER_AGENT},
                               allow_redirects=False, stream=True)
        except requests.RequestException as exc:
            raise IngestError(f"Could not fetch the page ({type(exc).__name__}).") from exc
        try:
            if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("Location"):
                current = urljoin(current, resp.headers["Location"])
                continue
            body = _read_limited(resp, limit)
        finally:
            resp.close()
        return current, resp, body
    raise IngestError("Too many redirects.")


def robots_allowed(session: requests.Session, url: str, timeout: float, resolver: Resolver) -> bool:
    """True unless robots.txt explicitly disallows our user agent. Fetch errors allow."""
    p = urlparse(url)
    robots_url = f"{p.scheme}://{p.netloc}/robots.txt"
    try:
        final, resp, body = _get(session, robots_url, timeout, resolver, 500_000)
    except IngestError:
        return True
    if resp.status_code != 200:
        return True
    rp = RobotFileParser()
    rp.parse(decode_bytes(body).splitlines())
    return rp.can_fetch(USER_AGENT, url)


def _linked_css(session: requests.Session, page_url: str, html: str, timeout: float,
                resolver: Resolver, warnings: list[str]) -> str:
    """Fetch up to MAX_CSS_FILES linked stylesheets; failures become warnings."""
    soup = BeautifulSoup(html, "html.parser")
    hrefs = []
    for link in soup.find_all("link", href=True):
        rel = link.get("rel") or []
        rel = rel if isinstance(rel, list) else [rel]
        if "stylesheet" in [r.lower() for r in rel]:
            hrefs.append(urljoin(page_url, str(link["href"])))
    parts = []
    for href in hrefs[:MAX_CSS_FILES]:
        try:
            _, resp, body = _get(session, href, timeout, resolver, MAX_CSS_BYTES)
            if resp.status_code == 200:
                parts.append(decode_bytes(body))
            else:
                warnings.append(f"Stylesheet returned HTTP {resp.status_code}: {href}")
        except IngestError as exc:
            warnings.append(f"Stylesheet skipped ({exc}): {href}")
    if len(hrefs) > MAX_CSS_FILES:
        warnings.append(f"Only the first {MAX_CSS_FILES} of {len(hrefs)} stylesheets were applied.")
    return "\n".join(parts)


def ingest_url(url: str, session: Optional[requests.Session] = None, timeout: float = TIMEOUT_S,
               respect_robots: bool = True, fetch_css: bool = True,
               resolver: Resolver = socket.getaddrinfo, role: Optional[str] = None) -> Journey:
    """Fetch one URL and return it as a one-page Journey.

    JavaScript is not executed, so content rendered client-side is missed
    (a Playwright scan is a Stage 8 stretch goal).
    """
    url = (url or "").strip()
    if not url:
        raise IngestError("Enter a URL.")
    if "://" not in url and not re.match(r"^[A-Za-z][\w+.-]*:(?!\d)", url):
        url = "https://" + url
    sess = session or requests.Session()
    if respect_robots and not robots_allowed(sess, url, timeout, resolver):
        raise IngestError("This site's robots.txt asks automated tools not to fetch that page.")
    final_url, resp, body = _get(sess, url, timeout, resolver, MAX_PAGE_BYTES)
    if resp.status_code >= 400:
        raise IngestError(f"The site returned HTTP {resp.status_code}.")
    ctype = resp.headers.get("Content-Type", "")
    if ctype and "html" not in ctype.lower():
        raise IngestError(f"That URL is not an HTML page (Content-Type: {ctype.split(';')[0]}).")
    html = decode_bytes(body)
    warnings: list[str] = []
    css = _linked_css(sess, final_url, html, timeout, resolver, warnings) if fetch_css else ""
    path_name = urlparse(final_url).path.rstrip("/").split("/")[-1] or urlparse(final_url).hostname or "page"
    page = ingest_html(html, name=path_name, role=role or guess_role(urlparse(final_url).path), extra_css=css)
    page.source = final_url
    page.warnings.extend(warnings)
    return build_journey([page], source=final_url)
