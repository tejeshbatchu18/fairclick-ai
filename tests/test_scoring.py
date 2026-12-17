"""Scoring: formula, bands, determinism, config."""
from __future__ import annotations

import math

import pytest

from detectors import default_registry
from scoring import band_for, compute_score, load_config


def f(pattern, conf, cid=None):
    return {"candidate_id": cid or f"{pattern}:{conf}", "pattern": pattern, "confidence": conf}


def test_formula_and_band():
    r = compute_score([f("drip_pricing", 0.9), f("false_urgency", 0.8)])
    raw = 3 * 0.9 + 2 * 0.8
    assert r.raw == pytest.approx(raw)
    assert r.score == round(100 * (1 - math.exp(-0.30 * raw))) == 72
    assert r.band == "High" and r.counted == 2


def test_empty_is_zero_low():
    r = compute_score([])
    assert (r.score, r.band, r.raw) == (0, "Low", 0)


@pytest.mark.parametrize("score,band", [(0, "Low"), (24, "Low"), (25, "Moderate"), (49, "Moderate"),
                                        (50, "High"), (74, "High"), (75, "Very high"), (100, "Very high")])
def test_band_edges(score, band):
    assert band_for(score, load_config()) == band


def test_deterministic_and_order_independent():
    items = [f("drip_pricing", 0.9, "a"), f("nagging", 0.6, "b"), f("basket_sneaking", 0.7, "c")]
    a = compute_score(items).to_dict()
    b = compute_score(list(reversed(items))).to_dict()
    assert a == b


def test_spec_weights_in_config():
    w = load_config().weights
    spec = {"drip_pricing": 3, "subscription_trap": 3, "basket_sneaking": 3, "false_urgency": 2,
            "confirmshaming": 2, "preselected_addon": 2, "consent_asymmetry": 2, "fake_scarcity": 1}
    for k, v in spec.items():
        assert w[k] == v


def test_config_weights_match_detector_registry():
    w = load_config().weights
    assert set(w) == set(default_registry.names())
    for name in w:
        assert default_registry.get(name).severity == w[name], name


def test_provisional_uses_fixed_confidence():
    r = compute_score([{"candidate_id": "x", "pattern": "drip_pricing", "confidence": None}], provisional=True)
    assert r.provisional and r.raw == 1.5 and "Provisional" in r.note


def test_unknown_pattern_and_bad_confidence():
    with pytest.raises(ValueError):
        compute_score([f("mystery", 0.5)])
    with pytest.raises(ValueError):
        compute_score([f("nagging", 1.5)])


def test_score_saturates_below_100():
    r = compute_score([f("drip_pricing", 1.0, str(i)) for i in range(10)])
    assert r.score == 100 and r.band == "Very high"
    r = compute_score([f("nagging", 1.0)])
    assert r.score == 26
