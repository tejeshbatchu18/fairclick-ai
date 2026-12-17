"""Detector plug-ins. Drop a new module here; it is auto-discovered.

Minimal detector:

    from detectors import Candidate, register_detector

    @register_detector("my_pattern", severity=2)
    def detect(page):
        return [Candidate(e.element_id, e.selector, e.text, "my_signal", e.context)
                for e in page.by_category("button") if "hurry" in e.text.lower()]
"""
from detectors._registry import (
    Candidate,
    DetectorIssue,
    DetectorRegistry,
    DetectorSpec,
    DuplicateDetectorError,
    RunResult,
    default_registry,
    discover_detectors,
    register_detector,
    run_detectors,
)

__all__ = [
    "Candidate", "DetectorIssue", "DetectorRegistry", "DetectorSpec", "DuplicateDetectorError",
    "RunResult", "default_registry", "discover_detectors", "register_detector", "run_detectors",
]
