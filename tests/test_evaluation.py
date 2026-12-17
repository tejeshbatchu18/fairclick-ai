"""Evaluation harness: matching logic, ground-truth integrity, S2/S3 code paths with fakes."""
from __future__ import annotations

import json

from detectors._labels import WORKING_LABELS
from evaluation.run_eval import (SHOP, Pred, evaluate, load_journeys, load_truth, main, score_predictions,
                                 table)
from tests.fakes import FakeLLM


def test_ground_truth_meets_spec():
    t = load_truth()
    assert len(t["patterns"]) >= 15
    assert len({p["pattern"] for p in t["patterns"]}) >= 10
    assert all(p["pattern"] in WORKING_LABELS for p in t["patterns"])
    clean_pages = sum(len(t["journeys"][j]) for j in t["clean_journeys"])
    assert clean_pages >= 6 and len(t["hard_negatives"]) >= 3
    roles = {f.split("/")[-1] for j in ("site_a", "site_b", "site_c") for f in t["journeys"][j]}
    assert roles == {"product.html", "cart.html", "checkout.html"}


def test_every_ground_truth_selector_exists_once():
    t = load_truth()
    js = load_journeys(t)
    for entry in t["patterns"] + t["hard_negatives"]:
        page = js[entry["journey"]].page(entry["page"])
        assert page is not None, entry
        assert len(page.soup.select(entry["selector"])) == 1, entry


def test_matching_rules():
    t = load_truth()
    js = load_journeys(t)
    gt = {"journey": "site_a", "page": "product", "selector": "#adp", "pattern": "preselected_addon"}
    t = {**t, "patterns": [gt]}
    good = Pred("site_a", "product", "#adp", "preselected_addon")
    container = Pred("site_a", "product", "form#buy", "preselected_addon")
    wrong_pattern = Pred("site_a", "product", "#adp", "false_urgency")
    r = score_predictions([good, good, wrong_pattern], t, js)
    assert (r["tp"], r["fp"], r["duplicates"], r["fn"]) == (1, 1, 1, 0)
    assert score_predictions([container], t, js)["tp"] == 1  # ancestor of the GT element counts
    assert score_predictions([], t, js)["recall"] == 0.0


def test_clean_and_hard_negative_counting():
    t = load_truth()
    js = load_journeys(t)
    preds = [Pred("clean_a", "product", "span#price", "fake_scarcity"),
             Pred("site_a", "product", "#delivery-cutoff", "false_urgency")]
    r = score_predictions(preds, t, js)
    assert r["clean_pages_flagged"] == 1 and r["hard_negatives_flagged"] == 1


def test_s1_only_when_no_llm(tmp_path):
    res = evaluate(None, "no key")
    assert res["systems"]["S2_llm_only"] == {"skipped": "no key"}
    s1 = res["systems"]["S1_rules_only"]
    assert s1["ground_truth"] == len(load_truth()["patterns"]) and s1["llm_calls"] == 0
    assert "optimistic" in res["note"]


class HallucinatingS2:
    """S2 stand-in: one finding per page with a made-up citation and a made-up quote."""

    name = "fake-s2"

    def __init__(self):
        self.calls = 0

    def generate_json(self, system, prompt, schema):
        self.calls += 1
        if "guideline_catalog" not in prompt:
            raise AssertionError("S2 must not receive retrieved text")
        return {"findings": [{"pattern": "false_urgency", "page_quote": "Totally invented sentence",
                              "guideline_chunk_ids": ["guideline:invented:9"], "confidence": 0.9,
                              "explanation": "x"}]}


class Router:
    """Sends S2 prompts to one fake and S3 prompts to FakeLLM."""

    name = "router"

    def __init__(self):
        self.s2, self.s3 = HallucinatingS2(), FakeLLM()
        self.api_calls = 0
        self.cache_hits = 0

    def generate_json(self, system, prompt, schema):
        return (self.s2 if "guideline_catalog" in prompt else self.s3).generate_json(system, prompt, schema)


def test_s2_and_s3_code_paths_with_fakes(tmp_path):
    llm = Router()
    res = evaluate(llm)
    s2, s3 = res["systems"]["S2_llm_only"], res["systems"]["S3_full"]
    pages = res["test_set"]["pages"]
    assert s2["llm_calls"] == pages and s2["hallucinated_citations"] == pages and s2["quotes_not_on_page"] == pages
    assert s2["tp"] == 0
    assert s3["rejected_findings"] == 0 and s3["llm_calls"] == 9  # 9 shop pages have candidates, clean pages none
    assert s3["tp"] == res["systems"]["S1_rules_only"]["tp"]
    text = table(res)
    assert "S2 hallucinated citations" in text and "S3 findings rejected" in text


def test_cli_writes_results(tmp_path, capsys):
    out = tmp_path / "r.json"
    assert main(["--skip-llm", "--out", str(out)]) == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["systems"]["S2_llm_only"]["skipped"] == "skipped by --skip-llm"
    assert "S1_rules_only" in capsys.readouterr().out
