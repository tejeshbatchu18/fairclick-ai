"""All detectors together: registry/label consistency, the dark-pattern fixture journey,
the clean journey (zero candidates), determinism and DOM-verifiable evidence."""
from __future__ import annotations

from pathlib import Path

from detectors import default_registry, run_detectors
from detectors._labels import OFFICIAL_NAME, WORKING_LABELS
from scanner.ingest import ingest_files
from tests.conftest import FIXTURES

SPEC_SEVERITY = {
    "drip_pricing": 3, "subscription_trap": 3, "basket_sneaking": 3, "false_urgency": 2,
    "confirmshaming": 2, "preselected_addon": 2, "consent_asymmetry": 2, "fake_scarcity": 1,
}
EXPECTED_ON_FIXTURES = {
    ("false_urgency", "product", "countdown_timer"),
    ("fake_scarcity", "product", "low_stock_claim"),
    ("preselected_addon", "product", "checked_addon_with_price"),
    ("consent_asymmetry", "product", "no_equal_reject"),
    ("basket_sneaking", "cart", "item_from_preselected_addon"),
    ("basket_sneaking", "cart", "item_not_offered_on_product_page"),
    ("drip_pricing", "checkout", "fee_first_shown_late"),
    ("drip_pricing", "checkout", "total_increased_across_pages"),
    ("subscription_trap", "checkout", "trial_converts_to_paid"),
    ("subscription_trap", "checkout", "cancel_requires_contact"),
    ("confirmshaming", "checkout", "guilt_wording_on_decline"),
}


def _clean():
    return ingest_files(sorted((FIXTURES / "clean").glob("*.html")))


def test_every_detector_file_registered_and_labelled():
    files = {p.stem for p in Path("detectors").glob("*.py") if not p.stem.startswith("_")}
    assert files == set(default_registry.names())
    assert set(WORKING_LABELS) == set(default_registry.names())
    assert all(v is None for v in OFFICIAL_NAME.values()), "official names are mapped in Stage 3, not from memory"
    assert default_registry.discover_errors == {}


def test_spec_severity_weights():
    for name, weight in SPEC_SEVERITY.items():
        assert default_registry.get(name).severity == weight, name


def test_fixture_journey_finds_expected_candidates(journey):
    result = run_detectors(journey)
    assert result.issues == []
    found = {(c.detector, c.page_id, c.signal) for c in result.candidates}
    assert found == EXPECTED_ON_FIXTURES


def test_clean_journey_has_zero_candidates():
    result = run_detectors(_clean())
    assert result.issues == []
    assert result.candidates == [], [(c.detector, c.signal, c.text) for c in result.candidates]


def test_candidates_point_at_real_visible_elements(journey):
    for c in run_detectors(journey).candidates:
        page = journey.page(c.page_id)
        el = page.element(c.element_id)
        assert el is not None and el.visible
        assert c.selector == el.selector and c.text == el.text
        assert page.contains_text(c.text), c.text
        assert len(page.soup.select(c.selector)) == 1


def test_detectors_are_deterministic():
    files = [FIXTURES / n for n in ("product.html", "cart.html", "checkout.html", "shop.css")]
    a = [c.to_dict() for c in run_detectors(ingest_files(files)).candidates]
    b = [c.to_dict() for c in run_detectors(ingest_files(list(reversed(files)))).candidates]
    assert a == b
