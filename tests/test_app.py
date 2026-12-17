"""Streamlit UI smoke test (AppTest): loads, scans a sample, shows score, findings and exports."""
from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def app(monkeypatch, tmp_path):
    from streamlit.testing.v1 import AppTest

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("FAIRCLICK_EMBEDDINGS", "off")
    monkeypatch.setattr("rag.embeddings.load_env_file", lambda: None)
    monkeypatch.chdir(tmp_path)
    import service
    monkeypatch.setattr(service, "_SERVICE", None)
    return AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)


def test_app_loads_with_help_privacy_and_pending_banner(app):
    app.run()
    assert not app.exception
    md = " ".join(m.value for m in app.markdown)
    assert "Not legal advice" in md
    assert not any("Official guideline text is not loaded" in w.value for w in app.warning)  # loaded now
    assert any("Privacy" in i.value for i in app.info)
    assert [t.label for t in app.tabs] == ["URL", "Paste HTML", "Upload files", "Sample pages"]


def test_sample_scan_shows_results(app):
    app.run()
    sample = next(s for s in app.selectbox if s.label == "Sample journey")
    sample.select("Mock shop A - electronics").run()
    next(b for b in app.button if b.label == "Scan sample").click().run()
    assert not app.exception
    metrics = {m.label: m.value for m in app.metric}
    assert metrics["Rejected by verifier"] == "0"
    assert int(metrics["Unexplained (rules only)"]) == 8
    labels = [e.label for e in app.expander]
    assert any("possible, needs review" in x for x in labels)
    assert any("Provisional score" in c.value for c in app.caption)


def test_paste_scan_and_error(app):
    app.run()
    next(t for t in app.text_area if t.label == "Page source (HTML)").input("<button>No thanks, I hate saving money</button>").run()
    next(b for b in app.button if b.label == "Scan pasted HTML").click().run()
    assert not app.exception
    assert any("Confirm shaming" in e.label for e in app.expander)
