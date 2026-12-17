"""Dynamic scan with Playwright (stretch goal): render JavaScript, optionally reload to test timers.

    pip install playwright && python -m playwright install chromium
    (or set FAIRCLICK_BROWSER_CHANNEL=chrome to use an installed Google Chrome)

Safety: the start URL and every request the page makes go through the same
public-host check as the static fetcher, so a page cannot make the scanner
reach private or local addresses. robots.txt is respected.
"""
from __future__ import annotations

import os
import socket
import time
from typing import Any, Callable, Optional
from urllib.parse import urlparse

import requests

from scanner.ingest import (MAX_PAGE_BYTES, IngestError, Resolver, build_journey, check_public_host, guess_role,
                            ingest_html, ingest_rescan, robots_allowed)
from scanner.models import Journey

WAIT_MS = 2500
TIMEOUT_MS = 20000


def _playwright() -> Any:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise IngestError("Dynamic scan needs Playwright: pip install playwright, then "
                          "python -m playwright install chromium.") from exc
    return sync_playwright


def render(url: str, wait_ms: int = WAIT_MS, rescan_seconds: float = 0, resolver: Resolver = socket.getaddrinfo,
           respect_robots: bool = True, playwright_factory: Optional[Callable[[], Any]] = None,
           allow_private: bool = False) -> tuple[str, Optional[str], float]:
    """Return (html, html_after_reload or None, seconds between them)."""
    if not allow_private:
        check_public_host(url, resolver)
    if respect_robots and not allow_private and not robots_allowed(requests.Session(), url, 10, resolver):
        raise IngestError("This site's robots.txt asks automated tools not to fetch that page.")
    factory = playwright_factory or _playwright()
    channel = os.environ.get("FAIRCLICK_BROWSER_CHANNEL") or None
    with factory() as pw:
        browser = pw.chromium.launch(headless=True, channel=channel)
        try:
            page = browser.new_page()

            def guard(route: Any) -> None:
                try:
                    if not allow_private:
                        check_public_host(route.request.url, resolver)
                    route.continue_()
                except IngestError:
                    route.abort()

            page.route("**/*", guard)
            try:
                page.goto(url, wait_until="load", timeout=TIMEOUT_MS)
            except Exception as exc:  # noqa: BLE001 - playwright timeout/navigation errors
                raise IngestError(f"The page did not load in the browser ({type(exc).__name__}).") from None
            page.wait_for_timeout(wait_ms)
            first = page.content()
            second, elapsed = None, 0.0
            if rescan_seconds:
                t0 = time.monotonic()
                page.wait_for_timeout(int(rescan_seconds * 1000))
                page.reload(wait_until="load", timeout=TIMEOUT_MS)
                page.wait_for_timeout(wait_ms)
                second = page.content()
                elapsed = time.monotonic() - t0 + wait_ms / 1000
        finally:
            browser.close()
    for html in (first, second):
        if html and len(html.encode("utf-8", "ignore")) > MAX_PAGE_BYTES:
            raise IngestError("The rendered page is too large.")
    return first, second, elapsed


def dynamic_journey(url: str, rescan_seconds: float = 0, **kwargs: Any) -> Journey:
    """Rendered page as a Journey; with rescan_seconds, two snapshots across a reload."""
    first, second, elapsed = render(url, rescan_seconds=rescan_seconds, **kwargs)
    path = urlparse(url).path.rstrip("/").split("/")[-1] or urlparse(url).hostname or "page"
    role = guess_role(urlparse(url).path)
    if second is not None:
        j = ingest_rescan(first, second, max(elapsed, 0.001), name=path, role=role)
    else:
        j = build_journey([ingest_html(first, name=path, role=role)], source=url)
    for p in j.pages:
        p.source = url
    j.source = url
    return j
