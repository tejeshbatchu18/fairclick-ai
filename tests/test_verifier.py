"""Verifier rules V1-V6, using the fixture journey and FakeLLM edits that mimic hallucinations."""
from __future__ import annotations

import json

import pytest

from rag.kb_build import build_kb
from rag.pipeline import analyze
from rag.retriever import Retriever
from tests.fakes import FakeLLM


def run(journey, **edit):
    """Analyze the fixture journey with FakeLLM edits keyed by detector name."""
    return analyze(journey, Retriever(build_kb()), FakeLLM(edit=edit))


def rejected_for(result, detector):
    ids = {c.candidate_id for c in result.candidates if c.detector == detector}
    return [r for r in result.rejected if r.candidate_id in ids]


def test_clean_answers_all_verified(journey):
    r = run(journey)
    assert r.mode == "llm" and r.rejected == [] and r.unexplained == []
    assert len(r.findings) == len(r.candidates) == 11
    for f in r.findings:
        assert f.status == "verified" and f.tag == "possible, needs review"
        assert "possible" in f.explanation.lower() and "needs review" in f.explanation.lower()
        assert f.guideline_pending is False  # cites the official Annexure 1 text


# ---------------------------------------------------------------- V1
def test_v1_invented_citation_rejected(journey):
    r = run(journey, false_urgency=lambda i: {**i, "guideline_chunk_ids": ["guideline:made-up:1"]})
    rej = rejected_for(r, "false_urgency")
    assert [x.rule for x in rej] == ["V1"] and "not retrieved" in rej[0].reason
    assert not any(f.detector == "false_urgency" for f in r.findings)


def test_v1_citation_retrieved_for_another_candidate_rejected(journey):
    r0 = run(journey)
    other = next(b for b in r0.bundles if r0.candidates[[c.candidate_id for c in r0.candidates]
                                                       .index(b.candidate_id)].detector == "drip_pricing")
    foreign = other.guidelines[0].chunk.id  # drip pricing's own placeholder
    r = run(journey, confirmshaming=lambda i: {**i, "guideline_chunk_ids": [foreign]})
    assert [x.rule for x in rejected_for(r, "confirmshaming")] == ["V1"]


def test_v1_no_citation_rejected(journey):
    r = run(journey, fake_scarcity=lambda i: {**i, "guideline_chunk_ids": []})
    assert [x.rule for x in rejected_for(r, "fake_scarcity")] == ["V1"]


def test_v1_citation_for_different_pattern_rejected(journey):
    # relabel the countdown as basket sneaking while citing the false-urgency guideline
    r = run(journey, false_urgency=lambda i: {**i, "pattern": "basket_sneaking"})
    rej = rejected_for(r, "false_urgency")
    assert [x.rule for x in rej] == ["V1"] and "different pattern" in rej[0].reason


# ---------------------------------------------------------------- V2
def test_v2_invented_quote_rejected(journey):
    r = run(journey, drip_pricing=lambda i: {**i, "page_quote": "Hidden fee of ₹999 added silently"})
    rej = rejected_for(r, "drip_pricing")
    assert {x.rule for x in rej} == {"V2"} and len(rej) == 2


def test_v2_quote_from_hidden_text_rejected(journey):
    r = run(journey, fake_scarcity=lambda i: {**i, "page_quote": "Secret upsell ₹999"})
    assert [x.rule for x in rejected_for(r, "fake_scarcity")] == ["V2"]


def test_v2_whitespace_differences_allowed(journey):
    r = run(journey, fake_scarcity=lambda i: {**i, "page_quote": "Only 2   left\nin stock"})
    assert not rejected_for(r, "fake_scarcity")


# ---------------------------------------------------------------- V3
def test_v3_undefined_label_rejected(journey):
    r = run(journey, nagging=lambda i: i, fake_scarcity=lambda i: {**i, "pattern": "evil_upsell"})
    assert [x.rule for x in rejected_for(r, "fake_scarcity")] == ["V3"]


def test_none_is_dismissed_not_rejected(journey):
    r = run(journey, fake_scarcity=lambda i: {**i, "pattern": "none"})
    ids = {c.candidate_id for c in r.candidates if c.detector == "fake_scarcity"}
    assert set(r.dismissed) == ids and not rejected_for(r, "fake_scarcity")


# ---------------------------------------------------------------- V4
@pytest.mark.parametrize("bad", [
    "This possible fee needs review because it is ₹2,500 more than shown.",
    "A possible issue that needs review; the offer started on 3 March 2025.",
    "Possible pattern, needs review: Amazon uses the same trick.",
])
def test_v4_invented_amount_date_or_name_rejected(journey, bad):
    r = run(journey, confirmshaming=lambda i: {**i, "explanation": bad})
    assert [x.rule for x in rejected_for(r, "confirmshaming")] == ["V4"]


def test_v4_facts_from_cited_text_allowed(journey):
    ok = "The page shows Convenience fee: ₹149 only at checkout, a possible late fee that needs review."
    r = run(journey, drip_pricing=lambda i: {**i, "explanation": ok,
                                             "page_quote": i["page_quote"]})
    fee = [f for f in r.findings if f.signal == "fee_first_shown_late"]
    assert fee and fee[0].explanation == ok


# ---------------------------------------------------------------- V5
def test_v5_banned_sentence_removed(journey):
    bad = "This is illegal and violates consumer law. It is a possible trick that needs review."
    r = run(journey, confirmshaming=lambda i: {**i, "explanation": bad})
    f = next(f for f in r.findings if f.detector == "confirmshaming")
    assert f.explanation == "It is a possible trick that needs review."
    assert "removed legal-verdict wording" in f.rewritten


def test_v5_all_banned_replaced_by_template(journey):
    r = run(journey, confirmshaming=lambda i: {**i, "explanation": "This is unlawful."})
    f = next(f for f in r.findings if f.detector == "confirmshaming")
    assert f.explanation.startswith("This is a possible confirm shaming and needs review: the page shows")
    assert "explanation replaced by template" in f.rewritten


def test_v5_missing_required_words_added(journey):
    r = run(journey, fake_scarcity=lambda i: {**i, "explanation": "The page claims low stock."})
    f = next(f for f in r.findings if f.detector == "fake_scarcity")
    assert f.explanation == ("Possible false urgency (scarcity / social-proof claim), needs review: "
                             "The page claims low stock.")


def test_v5_banned_advice_replaced(journey):
    r = run(journey, fake_scarcity=lambda i: {**i, "user_advice": "Report this illegal shop."})
    f = next(f for f in r.findings if f.detector == "fake_scarcity")
    assert "illegal" not in f.user_advice.lower() and f.user_advice


def test_v5_long_explanation_trimmed(journey):
    long = "One possible issue needs review. Two. Three. Four."
    r = run(journey, fake_scarcity=lambda i: {**i, "explanation": long})
    f = next(f for f in r.findings if f.detector == "fake_scarcity")
    assert f.explanation == "One possible issue needs review. Two."


def test_no_banned_words_anywhere_in_output(journey):
    bad = lambda i: {**i, "explanation": "Clearly illegal. Violates rules.", "user_advice": "Unlawful, sue them."}
    r = run(journey, **{d: bad for d in ("false_urgency", "drip_pricing", "confirmshaming")})
    text = json.dumps([f.to_dict() for f in r.findings + r.low_confidence]).lower()
    for w in ("illegal", "violat", "unlawful"):
        assert w not in text


# ---------------------------------------------------------------- V6 + schema
def test_v6_low_confidence_kept_separately(journey):
    r = run(journey, fake_scarcity=lambda i: {**i, "confidence": 0.3})
    assert [f.detector for f in r.low_confidence] == ["fake_scarcity"]
    assert not any(f.detector == "fake_scarcity" for f in r.findings)


@pytest.mark.parametrize("conf", [1.5, -0.1, "high", None, True])
def test_bad_confidence_rejected(journey, conf):
    r = run(journey, fake_scarcity=lambda i: {**i, "confidence": conf})
    assert [x.rule for x in rejected_for(r, "fake_scarcity")] == ["SCHEMA"]


def test_missing_field_rejected(journey):
    def drop(i):
        i.pop("page_quote")
        return i
    r = run(journey, fake_scarcity=drop)
    assert [x.rule for x in rejected_for(r, "fake_scarcity")] == ["SCHEMA"]


def test_rejected_log_written_and_counted(journey, tmp_path):
    log = tmp_path / "rejected.jsonl"
    r = analyze(journey, Retriever(build_kb()),
                FakeLLM(edit={"false_urgency": lambda i: {**i, "guideline_chunk_ids": ["x"]}}), rejected_log=log)
    lines = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]
    assert r.rejected_count == len(lines) == 1 and lines[0]["rule"] == "V1"
