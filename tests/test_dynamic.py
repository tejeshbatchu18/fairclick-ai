"""Dynamic (Playwright) scan: real headless browser when available, against a local test server."""
from __future__ import annotations

import http.server
import os
import shutil
import threading
from functools import partial

import pytest

from detectors import run_detectors
from scanner.dynamic import dynamic_journey, render
from scanner.ingest import IngestError

pytest.importorskip("playwright.sync_api")
HAS_CHROME = shutil.which("google-chrome") or shutil.which("chromium")

JS_PAGE = """<!DOCTYPE html><html><body><h1>Deal</h1><div id="t" class="countdown"></div>
<script>
 // A fake timer that restarts at 10 minutes on every page load.
 document.getElementById('t').textContent = 'Offer ends in 00:10:00';
 const p = document.createElement('p'); p.textContent = 'Only 2 left in stock'; document.body.appendChild(p);
</script></body></html>"""


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    root = tmp_path_factory.mktemp("site")
    (root / "deal.html").write_text(JS_PAGE, encoding="utf-8")
    handler = partial(http.server.SimpleHTTPRequestHandler, directory=str(root))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    httpd.RequestHandlerClass.log_message = lambda *a: None
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def test_private_address_refused_before_browser_starts():
    def factory():
        raise AssertionError("browser must not start")
    with pytest.raises(IngestError, match="private or local"):
        render("http://127.0.0.1:9/x", playwright_factory=factory)


@pytest.mark.skipif(not HAS_CHROME, reason="no Chrome/Chromium installed")
def test_renders_javascript_and_detects_reset(server, monkeypatch):
    monkeypatch.setenv("FAIRCLICK_BROWSER_CHANNEL", "chrome" if shutil.which("google-chrome") else "")
    j = dynamic_journey(f"{server}/deal.html", rescan_seconds=8, allow_private=True, wait_ms=300)
    assert len(j) == 2 and j.pages[0].contains_text("Offer ends in 00:10:00")
    found = {(c.detector, c.signal) for c in run_detectors(j).candidates}
    assert ("fake_scarcity", "low_stock_claim") in found  # text only exists after JavaScript runs
    assert ("countdown_reset", "countdown_did_not_run_down") in found
