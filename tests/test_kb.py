"""KB1 build: placeholders when empty, splitting official text without rewording, label mapping.

All 'guideline' text in these tests is FAKE and says so. Real guideline wording is never
written into the code or tests.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from detectors._labels import WORKING_LABELS
from rag.kb_build import KB_DIR, PENDING_SOURCE, build_kb, split_header, split_sections, suggest_label

FAKE = "FAKE TEST TEXT, NOT OFFICIAL."


@pytest.fixture()
def kb_dir(tmp_path) -> Path:
    """A copy of kb/ with an empty guidelines folder."""
    d = tmp_path / "kb"
    shutil.copytree(KB_DIR / "playbook", d / "playbook")
    shutil.copytree(KB_DIR / "examples", d / "examples")
    (d / "guidelines").mkdir()
    shutil.copy(KB_DIR / "guidelines" / "README.md", d / "guidelines" / "README.md")
    return d


def test_empty_folder_gives_marked_placeholders(kb_dir):
    kb = build_kb(kb_dir)
    assert kb.status.pending is True
    assert "not loaded" in kb.status.message
    assert len(kb.guidelines) == len(WORKING_LABELS)
    for c in kb.guidelines:
        assert c.source == PENDING_SOURCE and c.reference == PENDING_SOURCE
        assert c.text.startswith(PENDING_SOURCE) and c.meta["placeholder"] is True
        assert c.pattern in WORKING_LABELS
    assert kb.status.guideline_files == []  # README is not loaded


def test_repo_kb_has_playbook_and_examples_for_every_label():
    kb = build_kb()
    assert {c.pattern for c in kb.playbook} == set(WORKING_LABELS)
    assert set(WORKING_LABELS) <= {c.pattern for c in kb.examples}
    assert sum(1 for c in kb.examples if c.pattern == "clean") >= 6
    for c in kb.all():
        for key in ("id", "kind", "pattern", "text", "source", "reference", "jurisdiction", "version"):
            assert key in c.to_dict()
    assert len({c.id for c in kb.all()}) == len(kb.all())


def test_one_file_per_pattern(kb_dir):
    (kb_dir / "guidelines" / "bs.txt").write_text(
        f"SOURCE: Fake Rules 2099\nREFERENCE: Fake Annex 9\nJURISDICTION: XX\nVERSION: 2099-01-01\n"
        f"PATTERN: Basket Sneaking\n\n{FAKE} Body about basket sneaking.\n", encoding="utf-8")
    kb = build_kb(kb_dir)
    real = [c for c in kb.guidelines if not c.meta.get("placeholder")]
    assert len(real) == 1
    c = real[0]
    assert c.pattern == "basket_sneaking" and c.meta["official_name"] == "Basket Sneaking"
    assert (c.source, c.reference, c.jurisdiction, c.version) == (
        "Fake Rules 2099", "Fake Annex 9 | Basket Sneaking", "XX", "2099-01-01")
    assert kb.status.pending is False
    assert "basket_sneaking" not in kb.status.unmapped_labels
    assert len(kb.guidelines) == len(WORKING_LABELS)  # 1 real + 14 placeholders
    assert kb.status.mapping_source["basket_sneaking"] == "auto"


def test_markdown_sections_keep_text_verbatim(kb_dir):
    body = (f"Intro words. {FAKE}\n\n## False Urgency\n{FAKE} Urgency body line.\n\n"
            f"## Disguised Advertisement\n{FAKE} Ad body.\n\n## Something Unrelated\n{FAKE} Other.\n")
    path = kb_dir / "guidelines" / "all.md"
    path.write_text("SOURCE: Fake Rules\n\n" + body, encoding="utf-8")
    kb = build_kb(kb_dir)
    real = [c for c in kb.guidelines if not c.meta.get("placeholder")]
    assert [c.meta["official_name"] for c in real] == ["Introduction", "False Urgency",
                                                       "Disguised Advertisement", "Something Unrelated"]
    assert all(c.text in body for c in real)
    assert kb.status.mapping == {"false_urgency": "False Urgency", "disguised_ad": "Disguised Advertisement"}
    assert "Something Unrelated" in kb.status.unmatched_sections


def test_numbered_split_with_split_after():
    text = (f"1. Short title {FAKE}\n2. Definitions {FAKE}\n3. Applicability {FAKE}\n"
            f"LIST OF FAKE PATTERNS\n1. False Urgency.- {FAKE} one\n2. Basket Sneaking.- {FAKE} two\n"
            f"3. Nagging.- {FAKE} three\n")
    header, body = split_header("SOURCE: Fake\nSPLIT: numbered\nSPLIT_AFTER: LIST OF FAKE PATTERNS\n\n" + text)
    secs = split_sections(body, header)
    assert [h for h, _ in secs] == ["Preamble", "Introduction", "False Urgency", "Basket Sneaking", "Nagging"]
    assert secs[0][1].startswith("1. Short title")


def test_pattern_map_override_and_label_header(kb_dir):
    g = kb_dir / "guidelines"
    (g / "a.txt").write_text(f"SOURCE: Fake\nPATTERN: Interface Interference\n\n{FAKE}", encoding="utf-8")
    (g / "b.txt").write_text(f"SOURCE: Fake\nPATTERN: Item Added Silently\nLABEL: basket_sneaking\n\n{FAKE}",
                             encoding="utf-8")
    (kb_dir / "pattern_map.json").write_text(json.dumps({"hidden_optout": "Interface Interference",
                                                         "nagging": ""}), encoding="utf-8")
    st = build_kb(kb_dir).status
    assert st.mapping["hidden_optout"] == "Interface Interference"
    assert st.mapping_source["hidden_optout"] == "pattern_map.json"
    assert st.mapping["basket_sneaking"] == "Item Added Silently"
    assert st.mapping_source["basket_sneaking"] == "LABEL header"


def test_bad_pattern_map_warns(kb_dir):
    (kb_dir / "pattern_map.json").write_text("{oops", encoding="utf-8")
    assert any("pattern_map.json" in w for w in build_kb(kb_dir).status.warnings)


def test_missing_source_warns(kb_dir):
    (kb_dir / "guidelines" / "x.txt").write_text(f"PATTERN: Nagging\n\n{FAKE}", encoding="utf-8")
    kb = build_kb(kb_dir)
    assert any("no SOURCE" in w for w in kb.status.warnings)
    assert next(c for c in kb.guidelines if c.pattern == "nagging").source == "x.txt"


def test_pdf_with_meta_sidecar(kb_dir):
    canvas = pytest.importorskip("reportlab.pdfgen.canvas")
    pdf = kb_dir / "guidelines" / "fake.pdf"
    cv = canvas.Canvas(str(pdf))
    for i, line in enumerate(["## False Urgency", f"{FAKE} urgency text", "## Nagging", f"{FAKE} nag text"]):
        cv.drawString(72, 750 - 20 * i, line)
    cv.save()
    (kb_dir / "guidelines" / "fake.meta.txt").write_text("SOURCE: Fake PDF\nREFERENCE: Fake No. 1\n", encoding="utf-8")
    kb = build_kb(kb_dir)
    assert kb.status.guideline_files == ["fake.pdf"]
    assert kb.status.mapping == {"false_urgency": "False Urgency", "nagging": "Nagging"}
    assert next(c for c in kb.guidelines if c.pattern == "nagging").source == "Fake PDF"


@pytest.mark.parametrize("heading,label", [
    ("False Urgency", "false_urgency"), ("Basket Sneaking", "basket_sneaking"),
    ("Confirm Shaming", "confirmshaming"), ("Subscription Trap", "subscription_trap"),
    ("Bait and Switch", "bait_and_switch"), ("Drip Pricing", "drip_pricing"),
    ("Disguised Advertisement", "disguised_ad"), ("Nagging", "nagging"),
    ("Trick Question", "trick_question"), ("Weather Report", None),
])
def test_suggest_label(heading, label):
    assert suggest_label(heading) == label


def test_display_name_uses_official_when_mapped(kb_dir):
    (kb_dir / "guidelines" / "n.txt").write_text(f"SOURCE: Fake\nPATTERN: Nagging\n\n{FAKE}", encoding="utf-8")
    kb = build_kb(kb_dir)
    assert kb.display_name("nagging") == "Nagging"
    assert kb.display_name("false_urgency") == WORKING_LABELS["false_urgency"]["title"]


def test_official_annexure_loaded_and_every_label_mapped():
    kb = build_kb()
    assert kb.status.pending is False and kb.status.unmapped_labels == []
    assert kb.status.guideline_files == ["ccpa_annexure1.txt"]
    real = [c for c in kb.guidelines if not c.meta.get("placeholder")]
    assert {c.meta["official_name"] for c in real} >= {"False Urgency", "Basket sneaking", "Drip pricing",
                                                       "Interface interference", "Saas billing", "Rogue Malwares"}
    fu = next(c for c in real if c.meta["official_name"] == "False Urgency")
    assert set(fu.meta["labels"]) == {"false_urgency", "fake_scarcity", "countdown_reset"}
    assert all(c.jurisdiction == "IN" and c.version == "2023-11-30" for c in real)
    assert kb.display_name("fake_scarcity") == "False Urgency (scarcity / social-proof claim)"
    assert kb.display_name("drip_pricing") == "Drip pricing"


def test_shared_section_accepted_by_verifier_for_each_label(journey):
    from rag.pipeline import analyze
    from rag.retriever import Retriever
    from tests.fakes import FakeLLM
    r = analyze(journey, Retriever(build_kb()), FakeLLM())
    assert r.rejected == [] and {f.detector for f in r.findings} >= {"false_urgency", "fake_scarcity",
                                                                     "consent_asymmetry", "preselected_addon"}
