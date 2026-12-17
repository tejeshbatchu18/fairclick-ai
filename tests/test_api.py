"""API end-to-end with FakeLLM and FakeEmbedder (no key, no network)."""
from __future__ import annotations

import json
import shutil

import pytest
from fastapi.testclient import TestClient

from api import create_app
from rag.kb_build import KB_DIR
from service import ScanService
from tests.conftest import FIXTURES
from tests.fakes import FakeEmbedder, FakeLLM

FILES = ["product.html", "cart.html", "checkout.html", "shop.css"]


@pytest.fixture()
def service(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    kb = tmp_path / "kb"
    shutil.copytree(KB_DIR, kb)
    return ScanService(kb_dir=kb, llm=FakeLLM(), embedder=FakeEmbedder(), store_dir=tmp_path / "scans",
                       feedback_log=tmp_path / "feedback.jsonl")


@pytest.fixture()
def client(service):
    return TestClient(create_app(service))


def _upload(client, names=FILES, **form):
    files = [("files", (n, (FIXTURES / n).read_bytes(), "text/html")) for n in names]
    return client.post("/scan", files=files, data=form)


def test_health_and_patterns(client):
    h = client.get("/health").json()
    assert h["status"] == "ok" and h["llm"] is True and h["kb_pending"] is False
    pats = client.get("/patterns").json()
    assert len(pats) == 15 and {p["label"] for p in pats} >= {"drip_pricing", "nagging"}
    dp = next(p for p in pats if p["label"] == "drip_pricing")
    assert dp["weight"] == 3 and dp["official_name"] == "Drip pricing"


def test_scan_files_full_report(client):
    r = _upload(client)
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["mode"] == "llm" and rep["retrieval_mode"] == "hybrid" and rep["llm_batches"] == 3
    assert len(rep["findings"]) == 11 and rep["rejected_count"] == 0
    assert 0 <= rep["score"]["score"] <= 100 and rep["score"]["band"] in ("Low", "Moderate", "High", "Very high")
    assert rep["score"]["weights"]["drip_pricing"] == 3
    assert [p["role"] for p in rep["pages"]] == ["product", "cart", "checkout"]
    assert [x["amount"] for x in rep["price_journey"]] == [49999.0, 52297.0, 52446.0]
    assert "Not legal advice" in rep["disclaimer"]
    f = rep["findings"][0]
    assert f["tag"] == "possible, needs review" and f["dom_snippet"].startswith("<")
    assert all(cid in rep["chunks"] for cid in f["guideline_chunk_ids"])
    assert rep["counts_by_pattern"]["drip_pricing"]["verified"] == 2
    assert not rep["kb_status"]["pending"] and not any(x["guideline_pending"] for x in rep["findings"])
    cited = rep["chunks"][f["guideline_chunk_ids"][0]]
    assert cited["source"].startswith("Guidelines for Prevention and Regulation of Dark Patterns, 2023")


def test_same_input_same_id_and_score(client):
    a = _upload(client).json()
    b = _upload(client).json()
    assert a["id"] == b["id"] and a["score"] == b["score"]
    assert client.get(f"/scan/{a['id']}").json()["score"] == a["score"]


def test_scan_paste_and_roles(client):
    html = (FIXTURES / "checkout.html").read_text(encoding="utf-8")
    rep = client.post("/scan", data={"html": html, "name": "x.html", "roles": json.dumps({"x.html": "checkout"})}).json()
    assert rep["pages"][0]["role"] == "checkout"
    assert {f["detector"] for f in rep["findings"]} == {"subscription_trap", "confirmshaming"}


@pytest.mark.parametrize("data,status", [
    ({}, 400), ({"html": "<p>x</p>", "url": "https://a.example"}, 400), ({"html": "<p>x</p>", "roles": "[1]"}, 400),
    ({"html": "<p>x</p>", "language": "fr"}, 400), ({"url": "ftp://x/y"}, 400), ({"html": "x", "rescan_seconds": 999}, 400),
])
def test_bad_requests(client, data, status):
    assert client.post("/scan", data=data).status_code == status


def test_unknown_scan_404(client):
    assert client.get("/scan/nope").status_code == 404
    assert client.get("/report/nope.pdf").status_code == 404
    assert client.get("/scan/../../etc").status_code == 404


def test_pdf(client):
    rep = _upload(client).json()
    r = client.get(f"/report/{rep['id']}.pdf")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert r.content[:5] == b"%PDF-" and len(r.content) > 3000


def test_annotated_preview_is_sanitized(client):
    rep = _upload(client).json()
    r = client.get(f"/scan/{rep['id']}/page/product")
    html = r.text
    assert r.status_code == 200 and "script-src 'none'" in r.headers["content-security-policy"]
    assert "<script" not in html.lower() and "data-fc=" in html and "needs review" in html


def test_complaint_draft(client):
    rep = _upload(client).json()
    text = client.get(f"/scan/{rep['id']}/complaint").text
    assert "possible" in text.lower() and "Not legal advice" in text
    for word in ("illegal", "violat", "unlawful"):
        assert word not in text.lower()


def test_feedback_confirm_adds_example(client, service):
    rep = _upload(client).json()
    cid = rep["findings"][0]["candidate_id"]
    before = len(service.kb.examples)
    r = client.post("/feedback", json={"scan_id": rep["id"], "candidate_id": cid, "verdict": "confirm"}).json()
    assert r["example_added"] is True and len(service.kb.examples) == before + 1
    again = client.post("/feedback", json={"scan_id": rep["id"], "candidate_id": cid, "verdict": "confirm"}).json()
    assert again["example_added"] is False
    rej = client.post("/feedback", json={"scan_id": rep["id"], "candidate_id": cid, "verdict": "reject"}).json()
    assert rej["verdict"] == "reject"
    assert client.post("/feedback", json={"scan_id": rep["id"], "candidate_id": cid, "verdict": "maybe"}).status_code == 400
    assert len(service.feedback_log.read_text(encoding="utf-8").splitlines()) == 3


def test_rules_only_service_gives_provisional_score(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    svc = ScanService(llm=None, embedder=None, store_dir=tmp_path / "s")
    rep = svc.scan(files=[(n, (FIXTURES / n).read_bytes()) for n in FILES])
    assert rep["mode"] == "rules_only" and rep["score"]["score"] == 0
    assert rep["provisional_score"]["provisional"] is True and rep["provisional_score"]["score"] > 0
    assert len(rep["unexplained"]) == 11


def test_clean_shop_scores_zero(client):
    names = ["product.html", "cart.html", "checkout.html"]
    files = [("files", (n, (FIXTURES / "clean" / n).read_bytes(), "text/html")) for n in names]
    rep = client.post("/scan", files=files).json()
    assert rep["findings"] == [] and rep["score"]["score"] == 0 and rep["score"]["band"] == "Low"


def test_hindi_translation_kept_when_safe(service, tmp_path):
    def add_local(i):
        return {**i, "explanation_local": "यह एक संभावित पैटर्न है, समीक्षा आवश्यक है।", "user_advice_local": "भुगतान से पहले जाँचें।"}
    service.llm = FakeLLM(edit={"false_urgency": add_local, "fake_scarcity": lambda i: {
        **i, "explanation_local": "₹5000 का नुकसान", "user_advice_local": "x"}})
    rep = service.scan(files=[(n, (FIXTURES / n).read_bytes()) for n in FILES], language="hi")
    fu = next(f for f in rep["findings"] if f["detector"] == "false_urgency")
    fs = next(f for f in rep["findings"] if f["detector"] == "fake_scarcity")
    assert fu["explanation_local"].startswith("यह") and fu["language"] == "hi"
    assert fs["explanation_local"] == ""  # invented number -> translation dropped, English kept


def test_preview_has_csp_meta(client):
    rep = _upload(client).json()
    html = client.get(f"/scan/{rep['id']}/page/product").text
    assert "Content-Security-Policy" in html and "default-src 'none'" in html


def test_sanitizer_removes_active_content():
    from report.annotate import annotate
    evil = ('<html><head><meta http-equiv="refresh" content="0;url=https://x"><base href="https://evil"></head>'
            '<body><img src="https://track/x.gif" onerror="alert(1)"><a href="javascript:alert(2)">x</a>'
            '<iframe src="https://evil"></iframe><style>@import url(https://evil/x.css); p{background:url(https://t)}</style>'
            '<form action="https://steal"><input name="card"></form><p id="t">Hi</p></body></html>')
    out = annotate(evil, [{"selector": "p#t", "display_name": "X", "status": "verified"}]).lower()
    for bad in ("onerror", "javascript:", "<iframe", "@import", "https://track", "https://steal", "<base", "refresh"):
        assert bad not in out, bad
    assert 'data-fc="1"' in out
