"""Detector registry: decorator, validation, auto-discovery, isolated runs."""
from __future__ import annotations

import sys
import textwrap

import pytest

from detectors import Candidate, DetectorRegistry, DuplicateDetectorError, default_registry, discover_detectors
from scanner.ingest import ingest_pasted


@pytest.fixture()
def reg() -> DetectorRegistry:
    return DetectorRegistry()


def _cand(e, signal="s"):
    return Candidate(e.element_id, e.selector, e.text, signal, e.context)


def test_register_and_run(reg, journey):
    @reg.register("button_watch", severity=2)
    def detect(page):
        """Flags every button."""
        return [_cand(e, "is_button") for e in page.by_category("button")]

    spec = reg.get("button_watch")
    assert spec.severity == 2.0 and spec.scope == "page" and spec.description == "Flags every button."
    result = reg.run(journey)
    assert result.issues == []
    texts = [c.text for c in result.candidates]
    assert "Add to cart" in texts and "Pay now" in texts
    c = result.candidates[0]
    assert c.detector == "button_watch" and c.page_id == "product"
    assert c.candidate_id.startswith("button_watch:")
    assert journey.page(c.page_id).element(c.element_id) is not None


def test_run_is_deterministic(reg, journey):
    @reg.register("prices", severity=1)
    def detect(page):
        return [_cand(e) for e in reversed(page.by_category("price"))]  # unordered on purpose

    a = [c.to_dict() for c in reg.run(journey).candidates]
    b = [c.to_dict() for c in reg.run(journey).candidates]
    assert a == b
    pages = [c["page_id"] for c in a]
    assert pages == sorted(pages, key=["product", "cart", "checkout"].index)


def test_duplicate_candidates_collapsed(reg, product):
    @reg.register("dupes", severity=1)
    def detect(page):
        e = page.by_category("button")[0]
        return [_cand(e), _cand(e)]

    result = reg.run(product)
    assert len(result.candidates) == 1
    assert result.candidates[0].page_id == "product"  # single Page -> only that page


@pytest.mark.parametrize("kwargs", [
    {"name": "Bad Name", "severity": 1}, {"name": "ok", "severity": 0},
    {"name": "ok", "severity": -1}, {"name": "ok", "severity": "high"},
    {"name": "ok", "severity": True}, {"name": "ok", "severity": 1, "scope": "site"},
])
def test_invalid_registration(reg, kwargs):
    with pytest.raises(ValueError):
        reg.register(**kwargs)


def test_wrong_signature_rejected(reg):
    with pytest.raises(TypeError):
        @reg.register("two_args", severity=1)
        def detect(page, extra):
            return []


def test_duplicate_name_from_other_function_rejected(reg):
    @reg.register("same", severity=1)
    def detect_a(page):
        return []

    with pytest.raises(DuplicateDetectorError):
        @reg.register("same", severity=1)
        def detect_b(page):
            return []


def test_crashing_detector_isolated(reg, journey):
    @reg.register("boom", severity=1)
    def boom(page):
        raise RuntimeError("bad selector")

    @reg.register("fine", severity=1)
    def fine(page):
        return [_cand(e) for e in page.by_category("timer")]

    result = reg.run(journey)
    assert len(result.candidates) == 1
    assert len(result.issues) == 3 and all(i.detector == "boom" for i in result.issues)


def test_invalid_outputs_reported(reg, product):
    @reg.register("bad_out", severity=1)
    def bad_out(page):
        return [Candidate("product:nope", "x", "t", "s"), "not a candidate"]

    @reg.register("not_list", severity=1)
    def not_list(page):
        return None

    result = reg.run(product)
    assert result.candidates == []
    msgs = sorted(i.message for i in result.issues)
    assert any("unknown element_id" in m for m in msgs)
    assert any("non-Candidate" in m for m in msgs)
    assert any("expected list" in m for m in msgs)


def test_journey_scope_detector(reg, journey):
    @reg.register("cross_page", severity=3, scope="journey")
    def detect(j):
        last = j.pages[-1]
        e = last.by_category("price")[-1]
        c = _cand(e, "last_price")
        c.page_id = last.page_id
        return [c]

    result = reg.run(journey)
    assert [c.page_id for c in result.candidates] == ["checkout"]


def test_run_on_single_page_without_journey(reg):
    page = ingest_pasted("<button>Buy</button>").pages[0]
    page.journey = None

    @reg.register("b", severity=1)
    def detect(p):
        return [_cand(e) for e in p.by_category("button")]

    assert len(reg.run(page).candidates) == 1


def _write_plugin(path, mod, name):
    (path / f"{mod}.py").write_text(textwrap.dedent(f'''
        from detectors import Candidate, register_detector

        @register_detector("{name}", severity=2)
        def detect(page):
            return [Candidate(e.element_id, e.selector, e.text, "{name}_hit", e.context)
                    for e in page.by_category("button")]
    '''), encoding="utf-8")


def test_autodiscovery_needs_no_other_code_change(tmp_path, monkeypatch, product):
    pkg = tmp_path / "fc_test_plugins"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    _write_plugin(pkg, "first_detector", "first_plugin")
    (pkg / "_helper.py").write_text("raise RuntimeError('private modules are skipped')", encoding="utf-8")
    (pkg / "broken_detector.py").write_text("import not_a_real_module_xyz", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))

    with default_registry.isolated():
        imported = default_registry.discover("fc_test_plugins")
        assert imported == ["fc_test_plugins.first_detector"]
        assert "first_plugin" in default_registry
        assert "fc_test_plugins.broken_detector" in default_registry.discover_errors

        _write_plugin(pkg, "second_detector", "second_plugin")  # drop in a new file only
        default_registry.discover("fc_test_plugins")
        assert {"first_plugin", "second_plugin"} <= set(default_registry.names())
        assert default_registry.discover("fc_test_plugins")  # idempotent re-discovery

        run = default_registry.run(product, only=["first_plugin", "second_plugin"])
        detectors_hit = {c.detector for c in run.candidates}
        assert detectors_hit == {"first_plugin", "second_plugin"}

    assert "first_plugin" not in default_registry
    for m in [m for m in sys.modules if m.startswith("fc_test_plugins")]:
        sys.modules.pop(m)


def test_real_detectors_package_discovers_cleanly():
    with default_registry.isolated():
        discover_detectors()
        assert default_registry.discover_errors == {}
