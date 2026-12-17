"""Shared fixtures: parsed sample pages built from tests/fixtures."""
from __future__ import annotations

from pathlib import Path

import pytest

from scanner.ingest import ingest_files
from scanner.models import Journey, Page

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def _never_use_real_gemini(monkeypatch):
    """Tests must never read the developer's .env or call the real Gemini API (costs quota, can hang)."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr("rag.embeddings.load_env_file", lambda: None)
    monkeypatch.setattr("rag.llm.load_env_file", lambda: None)


@pytest.fixture()
def fixtures_dir() -> Path:
    return FIXTURES


@pytest.fixture()
def journey() -> Journey:
    """Product, cart and checkout pages plus shop.css, ingested as uploads."""
    files = [FIXTURES / n for n in ("checkout.html", "product.html", "cart.html", "shop.css")]
    return ingest_files(files)


@pytest.fixture()
def product(journey: Journey) -> Page:
    page = journey.page("product")
    assert page is not None
    return page


def find(page: Page, text: str, tag: str | None = None):
    """Most specific element (shortest text) containing `text`, optionally with a given tag."""
    hits = [e for e in page.elements if text in e.text and (tag is None or e.tag == tag)]
    if not hits:
        raise AssertionError(f"no element containing {text!r} (tag={tag})")
    return min(hits, key=lambda e: (len(e.text), e.order))


# ---------------------------------------------------------------- detector helpers
from detectors import default_registry, discover_detectors  # noqa: E402
from scanner.ingest import build_journey, ingest_files as _ingest_files, ingest_html  # noqa: E402

discover_detectors()


def page_of(html: str, name: str = "page.html", role: str | None = None):
    """One parsed page inside a one-page journey."""
    return build_journey([ingest_html(html, name=name, role=role)]).pages[0]


def journey_of(*pages: tuple[str, str]):
    """Journey from (filename, html) pairs; roles guessed from file names."""
    return _ingest_files([(name, html.encode("utf-8")) for name, html in pages])


def hits(detector: str, target) -> list:
    """Candidates from one detector on a page or journey (raises on detector issues)."""
    result = default_registry.run(target, only=[detector])
    assert result.issues == [], result.issues
    return result.candidates


def signals(detector: str, target) -> list[str]:
    return [c.signal for c in hits(detector, target)]
