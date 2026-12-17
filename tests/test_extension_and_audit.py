"""Stretch: browser extension (JS run in node with a fake chrome API) and auditor exit codes."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

import audit
from service import ScanService
from tests.conftest import FIXTURES
from tests.fakes import FakeEmbedder, FakeLLM

ROOT = Path(__file__).resolve().parent.parent


def test_manifest_v3():
    m = json.loads((ROOT / "extension" / "manifest.json").read_text(encoding="utf-8"))
    assert m["manifest_version"] == 3 and m["background"]["service_worker"] == "background.js"
    assert set(m["permissions"]) == {"activeTab", "scripting", "storage"}
    for f in ("background.js", "content.js", "popup.html", "popup.js"):
        assert (ROOT / "extension" / f).is_file()


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_extension_background_logic():
    r = subprocess.run(["node", str(ROOT / "tests" / "extension_background_test.mjs")], capture_output=True,
                       text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert "extension background ok" in r.stdout


@pytest.fixture()
def svc(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return ScanService(llm=FakeLLM(), embedder=FakeEmbedder(), store_dir=tmp_path / "s")


def _files(folder=FIXTURES, names=("product.html", "cart.html", "checkout.html", "shop.css")):
    return [str(folder / n) for n in names]


def test_audit_fails_on_risky_pages(svc, tmp_path, capsys):
    code = audit.main(["--files", *_files(), "--fail-on", "High", "--json", str(tmp_path / "a.json")], service=svc)
    assert code == audit.EXIT_RISK
    assert "FAIL" in capsys.readouterr().out
    assert json.loads((tmp_path / "a.json").read_text(encoding="utf-8"))["score"]["band"] in ("High", "Very high")


def test_audit_passes_clean_pages(svc):
    clean = FIXTURES / "clean"
    assert audit.main(["--files", *_files(clean, ("product.html", "cart.html", "checkout.html"))], service=svc) == 0


def test_audit_bad_input_and_require_llm(tmp_path, monkeypatch, svc):
    assert audit.main(["--files", str(tmp_path / "missing.html")], service=svc) == audit.EXIT_INPUT
    monkeypatch.chdir(tmp_path)
    no_llm = ScanService(llm=None, embedder=None, store_dir=tmp_path / "x")
    assert audit.main(["--files", *_files(), "--require-llm"], service=no_llm) == audit.EXIT_INPUT
    assert audit.main(["--files", *_files(), "--fail-on", "Very high"], service=no_llm) in (0, 3)
